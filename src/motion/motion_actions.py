"""Independent motion registry and action implementations for HUTB.
No simulator connection is made on import. Add new action classes and register
stable, append-only IDs in ACTIONS. The collector handles capture and storage.
"""
from dataclasses import dataclass
from collections import Counter
import math
import numpy as np


class RejectSample(Exception):
    pass


class SpawnFailure(RejectSample):
    pass


class FramingFailure(RejectSample):
    pass


class MotionFailure(RejectSample):
    pass


def xyz(loc):
    return [float(loc.x), float(loc.y), float(loc.z)]


def loc(carla, p):
    return carla.Location(x=float(p[0]), y=float(p[1]), z=float(p[2]))


def pose_dict(t):
    return {"location": xyz(t.location), "rotation": [float(t.rotation.pitch), float(t.rotation.yaw), float(t.rotation.roll)]}


def unit_xy(a, b):
    v = np.asarray(b[:2], dtype=float) - np.asarray(a[:2], dtype=float)
    n = np.linalg.norm(v)
    if n < 1e-6:
        raise SpawnFailure("Degenerate route")
    return v/n


@dataclass(frozen=True)
class ActionSpec:
    name: str
    class_id: int
    actor_kind: str
    route: str
    session: type
    speed: tuple
    distance: tuple
    height: tuple
    min_height: int
    revision: str = "1"
    reverse_vehicle: bool = False
    stationary: bool = False

    def required_distance(self, speed, dt, frames):
        return 0.8 if self.stationary else speed*dt*(8+5+frames+8)+0.5

    def camera_config(self):
        return {"speed": list(self.speed), "distance": list(self.distance),
                "height": list(self.height), "min_height": self.min_height}

    def config(self):
        return {"class_id": self.class_id, "actor_kind": self.actor_kind,
                "route": self.route, "implementation": self.session.__name__,
                "revision": self.revision, "reverse_vehicle": self.reverse_vehicle,
                "stationary": self.stationary, **self.camera_config()}

    def create(self, world, scene, rng, ordinal, previous, recovery, dt, num_frames, carla):
        return self.session(self, world, scene, rng, ordinal, previous,
                            recovery, dt, num_frames, carla)


def blueprint_candidates(bps, uses, skeletal, ordinal, recovery):
    if recovery:
        return bps
    proven = [bp for bp in bps if uses[bp.id] > 0]
    # Keep occasional exploration while avoiding repeated incompatible skeletons.
    pool = proven if skeletal and proven and ordinal % 5 != 0 else bps
    minimum = min(uses[bp.id] for bp in pool)
    return [bp for bp in pool if uses[bp.id] == minimum]


def spawn_single(world, spec, scene, rng, ordinal, previous, recovery, dt, num_frames, carla,
                 model_tokens=None, fixed_blueprint=None):
    category = spec.name
    walker = spec.actor_kind == "walker"
    pattern = "walker.pedestrian.*" if walker else "vehicle.*"
    bps = sorted(world.get_blueprint_library().filter(pattern), key=lambda bp: bp.id)
    if model_tokens is not None:
        bps = [bp for bp in bps if any(token in bp.id.lower() for token in model_tokens)]
    if not walker:
        bps = [bp for bp in bps if bp.has_attribute("number_of_wheels") and bp.get_attribute("number_of_wheels").as_int() == 4]
        cars = [bp for bp in bps if not any(s in bp.id.lower() for s in ("truck", "bus", "sprinter", "carlacola", "t2", "firetruck", "ambulance"))]
        bps = cars or bps
    if not bps:
        raise RuntimeError(f"No compatible blueprints for {category}")
    if fixed_blueprint is not None and all(bp.id != fixed_blueprint.id for bp in bps):
        raise SpawnFailure(f"{fixed_blueprint.id} is incompatible with {category}")
    uses = Counter(m["actor_model"] for m in previous if m["category"] == category)
    bp = rng.choice(blueprint_candidates(bps, uses, issubclass(spec.session, SkeletonAction), ordinal, recovery))
    bp = fixed_blueprint if fixed_blueprint is not None else bp
    attrs = {}
    if fixed_blueprint is None and bp.has_attribute("color"):
        colors = list(bp.get_attribute("color").recommended_values)
        if colors:
            attrs["color"] = rng.choice(colors)
            bp.set_attribute("color", attrs["color"])
    if bp.has_attribute("is_invincible"):
        bp.set_attribute("is_invincible", "true")
        attrs["is_invincible"] = "true"
    speed = rng.uniform(*spec.speed)
    points = scene[spec.route]
    reverse = bool(walker and ordinal % 2)
    # Leave room for warm-up, capture and delayed camera delivery.
    required = spec.required_distance(speed, dt, num_frames)
    # Preserve the planned orientation whenever possible; walking may reverse
    # direction if the planned side of the route cannot accept a spawn.
    orientations = [reverse, not reverse] if walker else ([True] if spec.reverse_vehicle else [False])
    ntries = 0
    last_pose = None
    for rev in orientations:
        route = list(reversed(points)) if rev else points
        a, b = [np.array(p, dtype=float) for p in (route[0], route[-1])]
        u = unit_xy(a, b)
        route_length = float(np.linalg.norm((b-a)[:2]))
        max_offset = min(6.0 if walker else 3.0,
                         route_length - required)
        if max_offset < 0.1:
            continue
        # Probe different offsets, not just the first metre of the route.
        offsets = [rng.uniform(0.1, min(1.0, max_offset))]
        offsets.extend(float(x) for x in np.linspace(0.1, max_offset, 4))
        offsets = list(dict.fromkeys(round(x, 4) for x in offsets))
        heights = (0.35, 0.65, 0.9) if walker else (0.35, 0.55)
        for height in heights:
            for offset in offsets:
                start = a + (b-a) * (offset / route_length)
                start[2] += height
                tf = carla.Transform(loc(carla, start), carla.Rotation(
                    yaw=float(math.degrees(math.atan2(u[1], u[0])) + (180 if spec.reverse_vehicle else 0))))
                ntries += 1
                last_pose = pose_dict(tf)
                actor = world.try_spawn_actor(bp, tf)
                if actor is not None:
                    attrs["spawn_probe_count"] = ntries
                    attrs["spawn_offset_m"] = offset
                    attrs["spawn_height_m"] = height
                    attrs["route_reversed"] = rev
                    return actor, u, speed, attrs, tf
    raise SpawnFailure(f"Actor spawn failed at {ntries} candidate poses; "
                       f"model={bp.id}, scene={scene['scene_id']}, last_pose={last_pose}")



class ActionSession:
    """Lifecycle for one clip. Subclasses own action-specific state and behavior.

    Override spawn/start/before_frame/observe/cleanup for more complex actions;
    observe returns (metadata, all target world-space vertices). The collector
    matches RGB frames to snapshot IDs and projects these vertices.
    """
    def __init__(self, spec, world, scene, rng, ordinal, previous, recovery, dt, num_frames, carla):
        self.spec, self.world, self.scene, self.rng = spec, world, scene, rng
        self.ordinal, self.previous, self.recovery = ordinal, previous, recovery
        self.sample_ordinal, self.sample_split = ordinal, ""
        self.dt, self.num_frames, self.carla = dt, num_frames, carla
        self.actor = None
        self.unit = None
        self.speed = 0.0
        self.attributes = {}
        self.spawn_transform = None
        self.parameters = {}
        self.constant_velocity = False

    def spawn(self):
        self.actor, self.unit, self.speed, self.attributes, self.spawn_transform = spawn_single(
            self.world, self.spec, self.scene, self.rng, self.ordinal,
            self.previous, self.recovery, self.dt, self.num_frames, self.carla)

    def start(self):
        raise NotImplementedError

    def before_frame(self, index):
        # Only recording ticks call this hook. Warm-up is handled by start().
        pass

    def after_frames(self):
        # Optional hook before delayed RGB frame drain. Do not destroy actors here.
        pass

    def camera_anchor(self):
        center = np.mean([xyz(v) for v in self.actor.bounding_box.get_world_vertices(self.actor.get_transform())], axis=0)
        forward = np.array([self.unit[0], self.unit[1], 0.0])
        return center + forward*self.camera_lead(), forward

    def camera_side(self, default):
        return default

    def camera_distance(self):
        return self.spec.distance

    def camera_angle(self, rng):
        return rng.uniform(80,100)

    def visual_quality(self, frames, timeline):
        return {}

    def camera_lead(self):
        return self.speed*self.dt*(5+(self.num_frames+1)/2)

    def observe(self, snapshot):
        state = snapshot.find(self.actor.id)
        if state is None:
            raise RejectSample("Actor disappeared")
        tf = state.get_transform()
        data = {"location": xyz(tf.location), "velocity": xyz(state.get_velocity()),
                "yaw": float(tf.rotation.yaw)}
        bounding_box = getattr(self, '_capture_bbox', None)
        if bounding_box is None:
            bounding_box = self.actor.bounding_box
        return data, bounding_box.get_world_vertices(tf)

    def additional_target_vertices(self):
        return ()

    def describe(self):
        return {"actor_model": self.actor.type_id, "actor_attributes": self.attributes,
                "speed": float(self.speed), "spawn_transform": pose_dict(self.spawn_transform),
                "motion_parameters": self.parameters, "route_direction_xy": self.unit.tolist()}

    def motion_quality(self, timeline):
        p, v, progress, lateral = self.trajectory(timeline)
        expected = self.speed*(self.num_frames-1)*self.dt
        if not .6*expected <= progress <= 1.4*expected or lateral > max(.75,.15*expected):
            raise MotionFailure(f"Motion displacement or direction invalid: forward={progress:.2f}, expected={expected:.2f}, lateral={lateral:.2f}")
        return self.displacement_stats(timeline, progress, lateral)

    def trajectory(self, timeline):
        p = np.array([r["location"] for r in timeline], dtype=float)
        v = np.array([r["velocity"] for r in timeline], dtype=float)
        delta = p[-1,:2]-p[0,:2]
        progress = float(np.dot(delta,self.unit))
        lateral = float(np.max(np.abs((p[:,0]-p[0,0])*self.unit[1]-(p[:,1]-p[0,1])*self.unit[0])))
        return p, v, progress, lateral

    def displacement_stats(self, timeline, progress, lateral):
        p = np.array([r["location"] for r in timeline])
        return {"displacement_m": float(np.linalg.norm(p[-1,:2]-p[0,:2])),
                "mean_speed_mps": progress/(timeline[-1]["timestamp"]-timeline[0]["timestamp"]),
                "lateral_displacement_m": lateral}

    def cleanup(self):
        if self.actor is not None:
            try:
                if self.constant_velocity:
                    self.actor.disable_constant_velocity()
            finally:
                self.actor.destroy()
                self.actor = None

    def walker_control(self, speed=0.0, jump=False):
        self.actor.apply_control(self.carla.WalkerControl(
            direction=self.carla.Vector3D(float(self.unit[0]),float(self.unit[1]),0.0),
            speed=float(speed),jump=bool(jump)))

    def set_vehicle_speed(self, speed):
        self.actor.enable_constant_velocity(self.carla.Vector3D(float(speed),0.0,0.0))
        self.constant_velocity = True


class Walking(ActionSession):
    def start(self):
        self.walker_control(self.speed)


class Running(Walking):
    # WalkerControl speed selects fast locomotion; animation must be visually verified.
    def motion_quality(self,timeline):
        stats=super().motion_quality(timeline)
        if stats["mean_speed_mps"]<2.15:
            raise MotionFailure("Running pace too slow; may overlap walking")
        return stats


class Driving(ActionSession):
    def start(self):
        self.actor.apply_control(self.carla.VehicleControl(throttle=0.0,brake=0.0,steer=0.0,
                                hand_brake=False,reverse=self.spec.reverse_vehicle))
        self.set_vehicle_speed(-self.speed if self.spec.reverse_vehicle else self.speed)


class VehicleRollover(ActionSession):
    """Physics-driven side tip, with a brief angular-velocity launch.

    No pose teleport, gravity disabling or automatic kinematic fallback.
    The final state must be a side rest, not a full rotation onto the roof.
    """
    def start(self):
        for name in ('set_simulate_physics', 'set_enable_gravity',
                     'set_target_angular_velocity', 'set_target_velocity'):
            if not hasattr(self.actor, name):
                raise RuntimeError(f'Rollover requires vehicle API: {name}')
        self.actor.set_simulate_physics(True)
        self.actor.set_enable_gravity(True)
        self.actor.apply_control(self.carla.VehicleControl(
            throttle=0., brake=0., steer=0., hand_brake=False))
        # Use sample ordinal, not scene variant or retry, to balance each split.
        self.side_sign = 1 if self.sample_ordinal % 2 == 0 else -1
        self.launch_frame = self.rng.randint(4, 6)
        self.launch_rate = self.rng.uniform(235., 350.)
        self.pulse_frames = self.rng.randint(3, 5)
        # CARLA roll convention versus angular-velocity vector may differ
        # across builds; feedback during launch corrects the command polarity.
        self.polarity = -1
        self.polarity_corrected = False
        self.baseline_roll = None
        self.baseline_tf = None
        self.parameters.update(direction='right' if self.side_sign > 0 else 'left',
            target_roll_sign=self.side_sign, launch_frame=self.launch_frame,
            launch_rate_deg_s=self.launch_rate, pulse_frames=self.pulse_frames,
            actuator='physics_angular_velocity_pulse', manual_visual_review=True)

    @staticmethod
    def wrap(angle):
        return (float(angle)+180.) % 360. - 180.

    def before_frame(self, index):
        tf = self.actor.get_transform()
        if index == 0:
            self.baseline_tf = tf
            self.baseline_roll = float(tf.rotation.roll)
            # Record an upright, nearly stationary vehicle before triggering.
            if abs(self.baseline_roll) > 10 or abs(tf.rotation.pitch) > 12:
                raise MotionFailure('Vehicle not upright before rollover')
        if index == self.launch_frame:
            # World-space longitudinal launch; do not use constant velocity.
            self.actor.set_target_velocity(self.carla.Vector3D(
                float(self.unit[0]*self.speed), float(self.unit[1]*self.speed), 0.))
        if self.launch_frame <= index < self.launch_frame+self.pulse_frames:
            signed = self.side_sign*self.wrap(tf.rotation.roll-self.baseline_roll)
            if index > self.launch_frame and signed < -3 and not self.polarity_corrected:
                self.polarity *= -1
                self.polarity_corrected = True
            # Do not inject further motion once the car is already tipping.
            if signed < 55:
                axis = tf.get_forward_vector()
                rate = self.polarity*self.side_sign*self.launch_rate
                self.actor.set_target_angular_velocity(self.carla.Vector3D(
                    float(axis.x*rate), float(axis.y*rate), float(axis.z*rate)))
        # After the short launch, let gravity, friction and collision act freely.
        self.parameters['command_polarity'] = self.polarity

    def camera_anchor(self):
        center, forward = super().camera_anchor()
        right = np.array([-self.unit[1], self.unit[0], 0.])
        return center + right*self.side_sign*.8 + np.array([0.,0.,.35]), forward

    def camera_lead(self):
        return self.speed*.65

    def camera_angle(self, rng):
        # Front/rear oblique view makes longitudinal-axis rotation visible.
        return rng.uniform(32., 50.) if self.ordinal % 2 == 0 else rng.uniform(130.,148.)

    def observe(self, snapshot):
        data, vertices = super().observe(snapshot)
        state = snapshot.find(self.actor.id)
        tf = state.get_transform()
        data.update(roll=float(tf.rotation.roll), pitch=float(tf.rotation.pitch),
                    angular_velocity=xyz(state.get_angular_velocity()),
                    bbox_bottom_z=float(min(v.z for v in vertices)))
        return data, vertices

    def motion_quality(self, timeline):
        rolls = np.degrees(np.unwrap(np.radians([r['roll'] for r in timeline])))
        baseline = float(np.median(rolls[:self.launch_frame]))
        angle = self.side_sign*(rolls-baseline)
        p = np.asarray([r['location'] for r in timeline], dtype=float)
        pitch = np.asarray([r['pitch'] for r in timeline], dtype=float)
        yaw = np.degrees(np.unwrap(np.radians([r['yaw'] for r in timeline])))
        bottom = np.asarray([r['bbox_bottom_z'] for r in timeline])
        ground = float(np.median(bottom[:self.launch_frame]))
        # Approximate road grade from the assigned straight route. Bounding-box
        # contact is only a geometric proxy, not a tire/contact sensor.
        a,b = np.asarray(self.scene[self.spec.route][0]),np.asarray(self.scene[self.spec.route][-1])
        grade = float((b[2]-a[2])/max(np.linalg.norm(b[:2]-a[:2]),1e-6))
        relative_bottom = bottom-ground-((p[:,:2]-p[0,:2])@self.unit)*grade
        first = float(np.max(np.abs(angle[:self.launch_frame])))
        peak = float(np.max(angle)); final = float(np.mean(angle[-5:]))
        increments = np.diff(angle)
        drift = float(np.max(np.linalg.norm(p[:,:2]-p[0,:2],axis=1)))
        if (abs(baseline)>10 or first>10 or not 80<=peak<=145 or
                not 65<=final<=120 or np.ptp(angle[-5:])>18 or
                np.max(np.abs(increments))>35 or np.sum(increments>4)<4 or
                np.min(angle)<-20 or np.max(np.abs(pitch))>35 or
                np.max(np.abs(yaw-yaw[0]))>50 or drift>6.5 or
                np.min(relative_bottom)<-.45 or np.max(relative_bottom)>1.0 or
                abs(float(np.mean(relative_bottom[-5:])))>.45):
            raise MotionFailure(f'Rollover not verified: peak={peak:.1f}, final={final:.1f}, '
                f'initial={first:.1f}, drift={drift:.2f}, '
                f'bbox ground range={relative_bottom.min():.2f}..{relative_bottom.max():.2f}')
        return {'displacement_m':float(np.linalg.norm(p[-1,:2]-p[0,:2])),
                'mean_speed_mps':float(np.linalg.norm(p[-1,:2]-p[0,:2])/(timeline[-1]['timestamp']-timeline[0]['timestamp'])),
                'peak_roll_deg':peak, 'final_roll_deg':final,
                'signed_final_roll_deg':self.side_sign*final,
                'roll_direction':self.parameters['direction'],
                'bbox_ground_min_m':float(relative_bottom.min()),
                'bbox_ground_max_m':float(relative_bottom.max())}


class VariableSpeed(Driving):
    """Controlled longitudinal velocity profile, not engine/brake dynamics."""
    increasing = True

    def start(self):
        # speed is sampled as the high endpoint, capped at route-safe value.
        low = self.rng.uniform(1.6, 2.2)
        high = self.speed
        self.v0, self.v1 = (low,high) if self.increasing else (high,low)
        self.parameters.update(start_speed_mps=self.v0,end_speed_mps=self.v1,
                               actuator="prescribed_local_velocity")
        self.actor.apply_control(self.carla.VehicleControl(throttle=0.0,brake=0.0,steer=0.0,hand_brake=False))
        self.set_vehicle_speed(self.v0)

    def before_frame(self, index):
        t = index/max(1,self.num_frames-1)
        self.set_vehicle_speed(self.v0+(self.v1-self.v0)*t)

    def camera_lead(self):
        return self.dt*(5*self.v0 + (self.num_frames/2)*(.75*self.v0+.25*self.v1))

    def motion_quality(self, timeline):
        p, v, progress, lateral = self.trajectory(timeline)
        # Use actual frame-to-frame displacement, not just commanded velocity.
        time = np.asarray([r["timestamp"] for r in timeline])
        projected = (np.diff(p[:,:2],axis=0) @ self.unit)/np.diff(time)
        n = max(4,len(projected)//5)
        first,last = float(np.mean(projected[:n])),float(np.mean(projected[-n:]))
        change = last-first
        slope = float(np.polyfit(time[1:]-time[1],projected,1)[0])
        sign = 1 if self.increasing else -1
        expected = .5*(self.v0+self.v1)*(time[-1]-time[0])
        corr = float(np.corrcoef(np.arange(len(projected)),projected)[0,1]) if np.std(projected)>1e-8 else 0.0
        if (not .65*expected <= progress <= 1.35*expected or lateral>max(.75,.15*expected)
                or sign*change<1.0 or sign*slope<.55 or sign*corr<.65
                or np.min(projected)<-.2):
            raise MotionFailure(f"Invalid speed trend: start={first:.2f}, end={last:.2f}, slope={slope:.2f}, corr={corr:.2f}")
        stats=self.displacement_stats(timeline,progress,lateral)
        stats.update(measured_start_speed_mps=first,measured_end_speed_mps=last,
                     speed_slope_mps2=slope,speed_trend_correlation=corr)
        return stats


class Accelerating(VariableSpeed):
    increasing = True


class Decelerating(VariableSpeed):
    increasing = False


class Jumping(ActionSession):
    def start(self):
        self.jump_frame = self.rng.randint(4,7)
        self.walker_control(0.0,False)
        self.parameters.update(jump_frame=self.jump_frame,actuator="WalkerControl.jump")

    def before_frame(self,index):
        # One pulse, followed by release. No artificial elevation or teleport fallback.
        self.walker_control(0.0,index==self.jump_frame)

    def camera_lead(self):
        return 0.0

    def camera_anchor(self):
        center, forward = super().camera_anchor()
        center[2] += .30
        return center,forward

    def motion_quality(self,timeline):
        p = np.array([r["location"] for r in timeline])
        z=p[:,2]
        baseline=float(np.median(z[:self.jump_frame]))
        peak=int(np.argmax(z))
        rise=float(z[peak]-baseline)
        final=float(np.mean(z[-4:])-baseline)
        drift=float(np.max(np.linalg.norm(p[:,:2]-p[0,:2],axis=1)))
        if (rise<.15 or peak<=self.jump_frame or peak>=len(z)-4 or abs(final)>.16 or drift>.55
                or z[peak]-float(np.min(z[peak:]))<.12):
            raise MotionFailure(f"Jump/landing not verified: rise={rise:.3f}, final={final:.3f}, drift={drift:.3f}, peak={peak}")
        return {"displacement_m":drift,"mean_speed_mps":0.0,"jump_height_m":rise,
                "landing_offset_m":final,"jump_peak_frame":peak}


class ForwardJump(Jumping):
    def start(self):
        super().start()
        self.walker_control(self.speed)

    def before_frame(self, index):
        self.walker_control(self.speed, index == self.jump_frame)

    def camera_lead(self):
        return ActionSession.camera_lead(self)

    def motion_quality(self, timeline):
        p, _, progress, lateral = self.trajectory(timeline)
        z = p[:, 2]
        baseline = float(np.median(z[:self.jump_frame]))
        peak = int(np.argmax(z))
        rise, finish = float(z[peak] - baseline), float(np.median(z[-4:]) - baseline)
        if (rise < 0.15 or not self.jump_frame < peak < len(z) - 4 or abs(finish) > 0.16
                or rise - finish < 0.12 or progress < 1.0 or lateral > 0.6):
            raise MotionFailure(f"Forward jump not verified: rise={rise:.2f}, landing={finish:.2f}, forward={progress:.2f} m")
        return {**self.displacement_stats(timeline, progress, lateral), "jump_height_m": rise,
                "landing_offset_m": finish, "jump_peak_frame": peak}


class TurningBody(ActionSession):
    """In-place root-yaw rotation. This is kinematic, not a skeletal turning animation."""
    def start(self):
        self.walker_control(0.0,False)
        self.angle=self.rng.uniform(85.0,145.0)*(1 if self.ordinal%2==0 else -1)
        self.parameters.update(turn_angle_deg=self.angle,actuator="kinematic_root_yaw")
        self.base_yaw=None

    def before_frame(self,index):
        tf=self.actor.get_transform()
        if self.base_yaw is None:
            self.base_yaw=float(tf.rotation.yaw)
        t=np.clip((index-3)/max(1,self.num_frames-8),0,1)
        smooth=float(t*t*(3-2*t))
        tf.rotation=self.carla.Rotation(pitch=tf.rotation.pitch,roll=tf.rotation.roll,
                                       yaw=self.base_yaw+self.angle*smooth)
        self.actor.set_transform(tf)

    def camera_lead(self):
        return 0.0

    def motion_quality(self,timeline):
        p=np.array([r["location"] for r in timeline])
        y=np.degrees(np.unwrap(np.radians([r["yaw"] for r in timeline])))
        change=float(y[-1]-y[0])
        drift=float(np.max(np.linalg.norm(p[:,:2]-p[0,:2],axis=1)))
        sign=1 if self.angle>0 else -1
        if (not .75*abs(self.angle)<=sign*change<=1.25*abs(self.angle) or drift>.40
                or np.min(sign*np.diff(y))<-8):
            raise MotionFailure(f"Body turn not verified: yaw change={change:.2f}, expected={self.angle:.2f}, drift={drift:.2f}")
        return {"displacement_m":drift,"mean_speed_mps":0.0,"yaw_change_deg":change}



# ---- Procedural skeletal actions (no external animation assets) ----

def smoothstep(t):
    t = float(np.clip(t, 0., 1.))
    return t*t*(3.-2.*t)


def rotation_matrix(tf):
    return np.asarray(tf.get_matrix(), dtype=float)[:3,:3]


def rotation_from_matrix(carla, r):
    # CARLA Transform convention: forward is the first column.
    pitch = math.asin(float(np.clip(r[2,0], -1., 1.)))
    if abs(math.cos(pitch)) > 1e-6:
        yaw = math.atan2(r[1,0], r[0,0])
        roll = math.atan2(-r[2,1], r[2,2])
    else:
        yaw = math.atan2(-r[0,1], r[1,1])
        roll = 0.
    return carla.Rotation(pitch=math.degrees(pitch), yaw=math.degrees(yaw), roll=math.degrees(roll))


def normalize(v):
    v = np.asarray(v, dtype=float)
    n = np.linalg.norm(v)
    if n < 1e-7:
        raise MotionFailure("Degenerate bone direction")
    return v/n


def axis_rotation(axis, angle):
    x,y,z = normalize(axis)
    k = np.array([[0.,-z,y],[z,0.,-x],[-y,x,0.]])
    return np.eye(3)+math.sin(angle)*k+(1-math.cos(angle))*(k@k)


def align_rotation(a,b):
    a,b=normalize(a),normalize(b)
    cross=np.cross(a,b); n=np.linalg.norm(cross); dot=float(np.clip(a@b,-1.,1.))
    if n < 1e-7:
        if dot>0: return np.eye(3)
        basis=np.eye(3)[int(np.argmin(np.abs(a)))]
        return axis_rotation(np.cross(a,basis),math.pi)
    return axis_rotation(cross,math.atan2(n,dot))


def joint_angle(a,b,c):
    return math.degrees(math.acos(float(np.clip(normalize(a-b)@normalize(c-b),-1.,1.))))


class SkeletonAction(ActionSession):
    """Procedural motion from the walker's own neutral pose, not mocap/IK animation."""
    bones = ()

    def start(self):
        self.walker_control(0.,False)
        for api in ('get_bones','set_bones','blend_pose','get_pose_from_animation'):
            if not hasattr(self.actor,api):
                raise RuntimeError(f"Walker skeleton API absent: {api}")
        if not hasattr(self.carla,'WalkerBoneControlIn'):
            raise RuntimeError('WalkerBoneControlIn is not available in the installed API')
        self.actor.get_pose_from_animation()
        current={b.name:b for b in self.actor.get_bones().bone_transforms}
        if any(n not in current for n in self.bones):
            raise SpawnFailure(f"Required skeleton missing: {sorted(set(self.bones)-set(current))}")
        self.base={n:current[n] for n in self.bones}
        self.pos={n:np.array(xyz(b.world.location)) for n,b in self.base.items()}
        self.world_rot={n:rotation_matrix(b.world) for n,b in self.base.items()}
        self.relative_rot={n:rotation_matrix(b.relative) for n,b in self.base.items()}
        self.parent_rot={n:self.world_rot[n]@self.relative_rot[n].T for n in self.base}
        yaw=math.radians(self.actor.get_transform().rotation.yaw)
        self.forward=np.array([math.cos(yaw),math.sin(yaw),0.])
        self.right=np.array([-math.sin(yaw),math.cos(yaw),0.])
        self.up=np.array([0.,0.,1.])
        self.configure()
        self.parameters.update(actuator='procedural_relative_bones',bones=list(self.bones),manual_visual_review=True)
        self.apply_pose(self.pose(0))

    def configure(self):
        pass

    def pose(self,index):
        raise NotImplementedError

    def relative_transform(self,name,delta=None,translation=None):
        p=np.array(xyz(self.base[name].relative.location))
        parent=self.parent_rot[name]
        r=self.relative_rot[name]
        if delta is not None:
            r=parent.T@delta@parent@r
        if translation is not None:
            p+=parent.T@translation
        return self.carla.Transform(loc(self.carla,p),rotation_from_matrix(self.carla,r))

    def apply_pose(self, changes):
        control=self.carla.WalkerBoneControlIn()
        control.bone_transforms=[(n,self.relative_transform(n,*changes.get(n,(None,None)))) for n in self.bones]
        self.actor.set_bones(control)
        self.actor.blend_pose(1.)

    def before_frame(self,index):
        self.apply_pose(self.pose(index))

    def camera_lead(self):
        return 0.

    def observe(self,snapshot):
        data,vertices=super().observe(snapshot)
        bones={b.name:b for b in self.actor.get_bones().bone_transforms}
        if any(n not in bones for n in self.bones):
            raise MotionFailure('Skeleton readback missing required bones')
        data['joints']={n:xyz(bones[n].world.location) for n in self.bones}
        # The capsule bbox alone does not include a raised hand. Add bone
        # points plus a small skin margin to the projected target extent.
        vertices=list(vertices)
        for n,p in data['joints'].items():
            for axis in range(3):
                for sign in (-1,1):
                    q=np.array(p); q[axis]+=sign*.10
                    vertices.append(loc(self.carla,q))
        return data,vertices

    def joint_series(self,timeline,name):
        return np.asarray([r['joints'][name] for r in timeline])

    def stationary_stats(self,timeline):
        p=np.asarray([r['location'] for r in timeline]); drift=float(np.max(np.linalg.norm(p[:,:2]-p[0,:2],axis=1)))
        if drift>.35: raise MotionFailure(f'Stationary skeletal actor drifted {drift:.3f} m')
        return {'displacement_m':drift,'mean_speed_mps':0.}

    def ramp(self,index):
        return smoothstep((index-4)/max(1,self.num_frames-10))


class ArmAction(SkeletonAction):
    bones=tuple(f'crl_{name}__{side}' for side in ('L','R') for name in ('arm','foreArm','hand'))

    def configure(self):
        self.side='R' if self.sample_ordinal%4 in (0,1) else 'L'
        self.arm=f'crl_arm__{self.side}'; self.elbow=f'crl_foreArm__{self.side}'; self.hand=f'crl_hand__{self.side}'
        self.out=self.right*(1 if self.side=='R' else -1)
        self.parameters['arm_side']=self.side
        self.upper=self.pos[self.elbow]-self.pos[self.arm]
        self.lower=self.pos[self.hand]-self.pos[self.elbow]

    def camera_angle(self,rng):
        # Front-oblique view exposes lateral arm motion.
        return rng.uniform(30.,55.)

    def camera_side(self,default):
        # Prefer seeing the moving arm, including left and right examples.
        return 1. if np.dot(self.out,np.array([-self.unit[1],self.unit[0],0.]))>=0 else -1.

    def arm_changes(self,upper_target,lower_target):
        a=align_rotation(self.upper,upper_target)
        # Rotate the lower segment in the baseline frame after compensating
        # for the shoulder's new orientation.
        b=align_rotation(self.lower,a.T@lower_target)
        return {self.arm:(a,None),self.elbow:(b,None)}

    def wrist_relative(self,timeline):
        return self.joint_series(timeline,self.hand)-self.joint_series(timeline,self.arm)


class ArmRaising(ArmAction):
    def configure(self):
        super().configure()
        self.raising=self.sample_ordinal%2==0
        self.angle=math.radians(self.rng.uniform(95.,130.))
        self.parameters.update(direction='raise' if self.raising else 'lower',target_angle_deg=math.degrees(self.angle))

    def pose(self,index):
        w=self.ramp(index); w=w if self.raising else 1.-w
        if w<1e-7: return {}
        # Lift one arm out from the body; preserve comfortable elbow bend.
        th=self.angle*w
        target=normalize(-self.up*math.cos(th)+self.out*math.sin(th)+.12*self.forward*math.sin(th))
        if w<.2:
            target=normalize((1-w/.2)*normalize(self.upper)+(w/.2)*target)
        upper=align_rotation(self.upper,target)
        return {self.arm:(upper,None)}

    def motion_quality(self,timeline):
        stats=self.stationary_stats(timeline); wrist=self.wrist_relative(timeline)
        rise=float(wrist[-3:,2].mean()-wrist[:3,2].mean())
        if (1 if self.raising else -1)*rise<.23:
            raise MotionFailure(f'Arm raise/lower not verified: wrist height change={rise:.3f}')
        return {**stats,'wrist_height_change_m':rise}


class Waving(ArmAction):
    def configure(self):
        super().configure(); self.cycles=self.rng.choice((2,3)); self.amplitude=math.radians(self.rng.uniform(26.,42.))
        self.parameters.update(cycles=self.cycles,forearm_swing_deg=math.degrees(self.amplitude))

    def pose(self,index):
        phase=2*math.pi*self.cycles*index/max(1,self.num_frames-1)
        upper=normalize(.90*self.out+.32*self.up+.16*self.forward)
        angle=self.amplitude*math.sin(phase)
        lower=normalize(math.cos(angle)*self.up+math.sin(angle)*self.out+.16*self.forward)
        return self.arm_changes(upper,lower)

    def motion_quality(self,timeline):
        stats=self.stationary_stats(timeline)
        elbow=self.joint_series(timeline,self.elbow); hand=self.joint_series(timeline,self.hand)
        swing=(hand-elbow)@self.out
        centered=swing-np.mean(swing); signs=np.sign(centered); crossings=int(np.sum(signs[1:]*signs[:-1]<0))
        span=float(np.ptp(swing)); height=float(np.mean(hand[:,2]-elbow[:,2]))
        if span<.10 or crossings<3 or height<.06:
            raise MotionFailure(f'Wave not verified: span={span:.3f}, crossings={crossings}, wrist_above_elbow={height:.3f}')
        return {**stats,'forearm_swing_m':span,'swing_zero_crossings':crossings}


class Bending(SkeletonAction):
    bones=('crl_hips__C','crl_spine__C','crl_spine01__C','crl_Head__C')
    def configure(self):
        self.bending=self.sample_ordinal%2==0; self.angle=math.radians(self.rng.uniform(35.,55.))
        self.parameters.update(direction='bend' if self.bending else 'straighten',bend_angle_deg=math.degrees(self.angle))

    def pose(self,index):
        w=self.ramp(index); w=w if self.bending else 1.-w
        # In numerical world coordinates +right rotation maps +up to +forward.
        a=axis_rotation(self.right,self.angle*w*.65)
        b=axis_rotation(self.right,self.angle*w*.35)
        return {'crl_spine__C':(a,None),'crl_spine01__C':(b,None)}

    def motion_quality(self,timeline):
        stats=self.stationary_stats(timeline)
        vector=self.joint_series(timeline,'crl_Head__C')-self.joint_series(timeline,'crl_hips__C')
        tilt=np.degrees(np.arctan2(vector@self.forward,vector[:,2]))
        change=float(tilt[-3:].mean()-tilt[:3].mean()); sign=1 if self.bending else -1
        if sign*change<20: raise MotionFailure(f'Bending not verified: torso tilt change={change:.2f}')
        return {**stats,'torso_tilt_change_deg':change}


class Squatting(SkeletonAction):
    bones=('crl_hips__C','crl_spine__C')+tuple(f'crl_{name}__{side}' for side in ('L','R') for name in ('thigh','leg','foot'))
    def configure(self):
        self.down=self.sample_ordinal%2==0; self.angle=math.radians(self.rng.uniform(42.,57.))
        self.parameters.update(direction='squat' if self.down else 'stand_up',thigh_flex_deg=math.degrees(self.angle))

    def pose(self,index):
        w=self.ramp(index); w=w if self.down else 1.-w
        th=self.angle*w; changes={}; foot_delta=[]
        for s in ('L','R'):
            hip,knee,ankle=(f'crl_{n}__{s}' for n in ('thigh','leg','foot'))
            v1=self.pos[knee]-self.pos[hip]; v2=self.pos[ankle]-self.pos[knee]
            a=axis_rotation(self.right,-th)
            desired=axis_rotation(self.right,th*.80)
            b=a.T@desired
            changes[hip]=(a,None); changes[knee]=(b,None)
            changes[ankle]=(desired.T,None)
            foot_delta.append(a@v1+desired@v2-v1-v2)
        # Translate pelvis to approximately keep both ankles in place.
        changes['crl_hips__C']=(None,-np.mean(foot_delta,axis=0))
        changes['crl_spine__C']=(axis_rotation(self.right,th*.35),None)
        return changes

    def motion_quality(self,timeline):
        stats=self.stationary_stats(timeline); hip=self.joint_series(timeline,'crl_hips__C')
        height=float(hip[-3:,2].mean()-hip[:3,2].mean()); sign=-1 if self.down else 1
        knee_changes=[]; foot_drift=[]
        for s in ('L','R'):
            a,b,c=(self.joint_series(timeline,f'crl_{n}__{s}') for n in ('thigh','leg','foot'))
            ang=np.array([joint_angle(x,y,z) for x,y,z in zip(a,b,c)])
            knee_changes.append(float(ang[-3:].mean()-ang[:3].mean()))
            foot_drift.append(float(np.max(np.linalg.norm(c-c[0],axis=1))))
        if sign*height<.10 or min(sign*x for x in knee_changes)<30 or max(foot_drift)>.30:
            raise MotionFailure(f'Squat not verified: pelvis={height:.3f}, knees={knee_changes}, ankle drift={foot_drift}')
        return {**stats,'pelvis_height_change_m':height,'knee_angle_changes_deg':knee_changes,'max_ankle_drift_m':max(foot_drift)}


# ---- Moving vehicle, door, and multi-actor actions ----
class Kicking(SkeletonAction):
    """One leg swings forward nearly straight and returns. Not an existing animation."""
    bones=('crl_hips__C','crl_spine__C')+tuple(f'crl_{name}__{side}' for side in ('L','R') for name in ('thigh','leg','foot'))

    def configure(self):
        # 踢哪条腿用序号取模平衡
        self.side='L' if self.sample_ordinal%2==0 else 'R'
        self.stance='R' if self.side=='L' else 'L'
        # 摆腿幅度 70~95°（v1.1 上调）：脚划出 0.4m+ 前向弧线，高于判据硬线 0.30m
        self.angle=math.radians(self.rng.uniform(70.,95.))
        self.parameters.update(kick_side=self.side,swing_deg=round(math.degrees(self.angle),1))

    def pose(self,index):
        w=self.ramp(index)
        if w<1e-7: return {}
        # 半正弦单脉冲：踢出去再收回来（与 Jumping 的单脉冲式样同构）
        th=self.angle*math.sin(math.pi*w)
        hip,knee,ankle=(f'crl_{n}__{self.side}' for n in ('thigh','leg','foot'))
        # 髋屈前摆：与 high_knee 同轴向同符号（试采证实该符号=膝盖前顶）
        a=axis_rotation(self.right,-th)
        # 膝只微折 0.15×：小腿近似跟摆（与高抬腿 0.85 大折叠在几何上区分——
        # 折叠小→脚在低处划大弧；折叠大→脚收到髋下）
        desired=axis_rotation(self.right,th*.15)
        b=a.T@desired
        # 脚踝补偿旋转使脚掌接近水平（比例试采校准）
        changes={hip:(a,None),knee:(b,None),ankle:(desired.T,None)}
        changes['crl_spine__C']=(axis_rotation(self.right,th*.10),None)
        return changes

    def motion_quality(self,timeline):
        stats=self.stationary_stats(timeline)
        foot=self.joint_series(timeline,f'crl_foot__{self.side}')
        stance=self.joint_series(timeline,f'crl_foot__{self.stance}')
        hips=self.joint_series(timeline,'crl_hips__C')
        # 前向踢出判据：脚相对骨盆的前向距离，峰值对基线的增量 ≥0.30m
        fwd=(foot-hips)@self.forward
        kick=float(np.max(fwd)-np.mean(fwd[:3]))
        # 脚高度上限：踢腿的脚划低弧（峰值 ≤0.55m）——与 high_knee 的脚收到 1.1m 严格分离
        zpeak=float(np.max(foot[:,2])-np.mean(foot[:3,2]))
        planted=float(np.max(np.linalg.norm(stance-stance[0],axis=1)))
        # 硬线：踢出 ≥0.30m；脚峰高 ≤0.55m；支撑脚 ≤0.07m
        if kick<.30 or zpeak>.55 or planted>.07:
            raise MotionFailure(f'Kick not verified: forward={kick:.3f}, foot_z_peak={zpeak:.3f}, stance_drift={planted:.3f}')
        return {**stats,'foot_forward_excursion_m':kick,'foot_z_peak_m':zpeak,'stance_foot_drift_m':planted,'kick_side':self.side}


class LookingAround(SkeletonAction):
    """The head turns left and right while the body stays still. Not an existing animation."""
    # 只动头骨；骨盆留作静止参照（不动，用于漂移统计的骨骼级校验）
    bones=('crl_hips__C','crl_Head__C')

    def configure(self):
        self.cycles=self.rng.choice((2,3))
        # 头转幅度 40~60°：左右张望一眼可辨；小于 30° 会被当噪声
        self.amplitude=math.radians(self.rng.uniform(40.,60.))
        self.parameters.update(cycles=self.cycles,head_turn_deg=round(math.degrees(self.amplitude),1))

    def pose(self,index):
        phase=2*math.pi*self.cycles*index/max(1,self.num_frames-1)
        # 绕竖轴转头：rotation around world up（relative_transform 内部做父系补偿）
        return {'crl_Head__C':(axis_rotation(self.up,self.amplitude*math.sin(phase)),None)}

    def observe(self,snapshot):
        data,vertices=super().observe(snapshot)
        bones={b.name:b for b in self.actor.get_bones().bone_transforms}
        r=rotation_matrix(bones['crl_Head__C'].world)
        # 头骨世界朝向的 yaw 相对躯干 yaw：转头判据的观测量（关节位置对转头不敏感）
        head_yaw=math.degrees(math.atan2(r[1,0],r[0,0]))
        data['head_yaw_deg']=float((head_yaw-data['yaw']+180.)%360.-180.)
        return data,vertices

    def motion_quality(self,timeline):
        stats=self.stationary_stats(timeline)
        h=np.degrees(np.unwrap(np.radians([r['head_yaw_deg'] for r in timeline])))
        span=float(np.ptp(h))
        centered=h-np.mean(h); signs=np.sign(centered)
        crossings=int(np.sum(signs[1:]*signs[:-1]<0))
        y=np.degrees(np.unwrap(np.radians([r['yaw'] for r in timeline])))
        root=float(abs(y[-1]-y[0]))
        # 硬线：头朝向摆幅 ≥35°；过零 ≥2 次；躯干根 yaw ≤10°
        if span<35. or crossings<2 or root>10.:
            raise MotionFailure(f'Look around not verified: span={span:.1f}deg, crossings={crossings}, root_yaw={root:.1f}deg')
        return {**stats,'head_yaw_span_deg':span,'head_yaw_crossings':crossings,'root_yaw_change_deg':root}


class TurningVehicle(Driving):
    """Physical steering at prescribed low longitudinal speed, measured curved motion."""
    def start(self):
        super().start(); self.sign=1 if self.sample_ordinal%2==0 else -1
        self.steer=self.sign*self.rng.uniform(.35,.55)
        self.parameters.update(steer=self.steer,direction='right' if self.sign>0 else 'left',actuator='steering_with_prescribed_speed')

    def before_frame(self,index):
        steer=self.steer*smoothstep((index-2)/6.)
        self.actor.apply_control(self.carla.VehicleControl(throttle=0.,brake=0.,steer=steer,hand_brake=False))
        self.set_vehicle_speed(self.speed)

    def camera_lead(self):
        return self.speed*self.dt*(5+(self.num_frames+1)/2)*.85

    def motion_quality(self,timeline):
        p,v,progress,lateral=self.trajectory(timeline)
        y=np.degrees(np.unwrap(np.radians([r['yaw'] for r in timeline])))
        change=float(y[-1]-y[0]); path=float(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1).sum())
        expected=self.speed*self.dt*(self.num_frames-1)
        if not .65*expected<=path<=1.35*expected or self.sign*change<15 or abs(change)>100 or lateral>4.0 or progress<1.5:
            raise MotionFailure(f'Vehicle turn invalid: yaw={change:.2f}, path={path:.2f}, lateral={lateral:.2f}')
        # Reject turns that leave the drivable road; this is a bend, not a junction turn.
        for pos in p[::4]:
            wp=self.world.get_map().get_waypoint(loc(self.carla,pos),project_to_road=True,lane_type=self.carla.LaneType.Driving)
            if wp is None or np.linalg.norm(np.array(xyz(wp.transform.location))[:2]-pos[:2])>float(wp.lane_width)/2+.25:
                raise MotionFailure('Vehicle turn left the drivable road')
        return {**self.displacement_stats(timeline,progress,lateral),'yaw_change_deg':change,'path_length_m':path}


class VehicleUTurn(Driving):
    """Sustained left steering using the short vehicles in the supplied pilot."""

    def spawn(self):
        self.actor, self.unit, self.speed, self.attributes, self.spawn_transform = spawn_single(
            self.world, self.spec, self.scene, self.rng, self.ordinal, self.previous,
            self.recovery, self.dt, self.num_frames, self.carla, model_tokens=('wuling-1', 'mini-4'),
            fixed_blueprint=getattr(self, 'appearance_blueprint', None))
        # The vehicle-local box is fixed; its world vertices still use each frame's transform.
        self._capture_bbox = self.actor.bounding_box

    def start(self):
        super().start()
        length = self.actor.bounding_box.extent.x * 2
        if length > 3.8:
            raise MotionFailure(f'U-turn needs a short vehicle: length={length:.2f} m')
        self.sign = -1
        self.steer = 1.0 if getattr(self, 'full_lock_in_capture', False) else self.rng.uniform(.92, 1.0)
        self.radius_est = length * .62 / math.tan(math.radians(35.) * self.steer) * 1.25
        self.parameters.update(steer=-self.steer, direction='left', radius_est_m=self.radius_est,
                               actuator='sustained_steering_prescribed_speed', manual_visual_review=True)

    def before_frame(self, index):
        if getattr(self, 'full_lock_in_capture', False):
            steer = self.sign * self.steer
        else:
            onset, ramp = getattr(self, 'steering_ramp', (2, 6))
            steer = self.sign * self.steer * smoothstep((index - onset) / ramp)
        self.actor.apply_control(self.carla.VehicleControl(throttle=0., brake=0., steer=steer, hand_brake=False))
        self.set_vehicle_speed(self.speed)

    def camera_lead(self):
        return 0.

    def camera_anchor(self):
        center, forward = super().camera_anchor()
        right = np.array([-self.unit[1], self.unit[0], 0.]) * self.sign
        return center + right * self.radius_est * 1.35 + forward * self.radius_est * .55, forward

    def motion_quality(self, timeline):
        positions, _, _, lateral = self.trajectory(timeline)
        angles = np.degrees(np.unwrap(np.radians([row['yaw'] for row in timeline])))
        change = float(angles[-1] - angles[0])
        turn = self.sign * change
        path = float(np.linalg.norm(np.diff(positions[:, :2], axis=0), axis=1).sum())
        duration = float(timeline[-1]['timestamp'] - timeline[0]['timestamp'])
        expected = self.speed * duration
        if not 130. <= turn <= 200. or not .65 * expected <= path <= 1.35 * expected:
            raise MotionFailure(f'U-turn invalid: yaw={change:.1f}, path={path:.2f}, expected={expected:.2f}')
        for position in positions[::4]:
            wp = self.world.get_map().get_waypoint(loc(self.carla, position), project_to_road=True,
                                                    lane_type=self.carla.LaneType.Driving)
            if wp is None or np.linalg.norm(np.asarray(xyz(wp.transform.location))[:2] - position[:2]) > wp.lane_width / 2 + .25:
                raise MotionFailure('U-turn left the drivable road')
        return {'displacement_m': float(np.linalg.norm(positions[-1, :2] - positions[0, :2])),
                'mean_speed_mps': path / duration, 'lateral_displacement_m': lateral,
                'yaw_change_deg': change, 'turn_direction': 'left', 'path_length_m': path}


class DoorOperation(ActionSession):
    def start(self):
        if not all(hasattr(self.actor,n) for n in ('open_door','close_door')) or not hasattr(self.carla,'VehicleDoor'):
            raise RuntimeError('Vehicle door API is unavailable')
        self.actor.apply_control(self.carla.VehicleControl(throttle=0.,brake=1.,hand_brake=True))
        self.opening=self.sample_ordinal%2==0
        self.side=1 if self.sample_ordinal%4 in (0,1) else -1
        self.door_name='FR' if self.side>0 else 'FL'; self.door=getattr(self.carla.VehicleDoor,self.door_name)
        self.parameters.update(direction='open' if self.opening else 'close',door=self.door_name,actuator='VehicleDoor',manual_visual_review=True)
        if self.opening: self.actor.close_door(self.door)
        else: self.actor.open_door(self.door)
        # Longer settling for open-to-close clips, before the camera is recorded.
        for _ in range(35): self.world.tick(30.)
        self.trigger=6
        self.parameters["trigger_frame"]=self.trigger

    def camera_side(self,default):
        # Keep the camera on the active door side even during framing recovery.
        return float(self.side)

    def camera_angle(self,rng):
        return rng.uniform(45.,65.)

    def camera_lead(self): return 0.

    def before_frame(self,index):
        if index==self.trigger:
            if self.opening: self.actor.open_door(self.door)
            else: self.actor.close_door(self.door)

    def observe(self,snapshot):
        data,vertices=super().observe(snapshot)
        # Vehicle bbox is often closed-door geometry. Reserve extra space for
        # the open door, on the active side, without claiming true door bounds.
        yaw=math.radians(data['yaw']); side=np.array([-math.sin(yaw),math.cos(yaw),0.])*self.side
        vertices=list(vertices)
        for v in list(vertices):
            vertices.append(loc(self.carla,np.array(xyz(v))+side*1.15))
        return data,vertices

    def motion_quality(self,timeline):
        p=np.asarray([r['location'] for r in timeline]); drift=float(np.max(np.linalg.norm(p-p[0],axis=1)))
        if drift>.25: raise MotionFailure(f'Vehicle moved during door action: {drift:.3f}')
        return {'displacement_m':drift,'mean_speed_mps':0.,'door_angle_verified':False,'manual_visual_review':True}

    def visual_quality(self,frames,timeline):
        # No documented door-angle getter. Use a temporal image-change screen,
        # not a claim that a physical door angle is measured.
        boxes=np.asarray([r['bbox'] for r in timeline]); x1,y1=boxes[:,:2].min(axis=0); x2,y2=boxes[:,2:].max(axis=0)
        a=frames[:,y1:y2,x1:x2].astype(np.float32)
        base=np.median(a[:4],axis=0); end=np.median(a[-4:],axis=0)
        difference=np.mean(np.abs(end-base),axis=2)
        mask=difference>18.
        fraction=float(mask.mean())
        curve=np.mean(np.abs(a-base),axis=(1,2,3)); quiet=float(np.max(curve[:self.trigger])); moved=float(np.mean(curve[-4:]))
        active=0
        if np.any(mask):
            increments=np.max(np.abs(np.diff(a,axis=0)),axis=3)
            steps=np.mean(increments[:,mask],axis=1)
            active=int(np.sum(steps[self.trigger-1:]>max(2.,float(np.max(steps[:self.trigger-1]))*1.3)))
        needs_review=not (.012<=fraction<=.65 and moved>=max(1.2,quiet*2.5) and active>=2)
        return {'door_changed_fraction':fraction,'door_active_frame_steps':active,
                'door_endpoint_change':moved,'door_visual_needs_review':bool(needs_review)}


class RelativeDistanceChange(ActionSession):
    """Two matched actors approaching or separating on one reserved route."""
    def spawn(self):
        from dataclasses import replace
        self.actors=[]; self.modes=[]
        # Each split has even counts: direction balanced independently of retries.
        self.approaching=self.sample_ordinal%2==0
        walker=self.sample_ordinal%4 in (0,3)
        # Alternate subtype pairing in test; even split sizes keep the two
        # actor kinds and approach/separate directions balanced.
        if self.sample_split=='test': walker=not walker
        self.kind='walker' if walker else 'vehicle'
        self.spec=replace(self.spec,actor_kind=self.kind,route='walking' if walker else 'driving',
                          distance=(5.,7.) if walker else (11.,15.),height=(.45,1.1) if walker else (1.0,2.0),min_height=55 if walker else 40)
        pts=self.scene[self.spec.route]; a,b=np.array(pts[0]),np.array(pts[-1]); self.unit=unit_xy(a,b)
        length=float(np.linalg.norm(b[:2]-a[:2])); center=(a+b)/2
        center+=np.array([*self.unit,0.])*self.rng.uniform(-.35,.35)
        self.speed=self.rng.uniform(.85,1.15) if walker else self.rng.uniform(1.35,1.65)
        # Include 13 warm-up ticks and 40 recording ticks. Keep bodies separated.
        separation=(7.8 if self.approaching else 2.5) if walker else (15.8 if self.approaching else 7.0)
        if separation>length-1.: raise SpawnFailure('Route too short for pair')
        pattern='walker.pedestrian.*' if walker else 'vehicle.*'
        bps=sorted(self.world.get_blueprint_library().filter(pattern),key=lambda b:b.id)
        if not walker:
            bps=[bp for bp in bps if bp.has_attribute('number_of_wheels') and bp.get_attribute('number_of_wheels').as_int()==4 and not any(k in bp.id.lower() for k in ('truck','bus','sprinter','carlacola','t2','firetruck','ambulance'))]
        if not bps: raise SpawnFailure('No compatible pair blueprints')
        self.pair_poses=[]; self.pair_attributes=[]
        for i,side in enumerate((-1,1)):
            move=self.unit*side*(-1 if self.approaching else 1)
            pos=center+np.array([*self.unit,0.])*side*separation/2
            # Interpolate road elevation at each actor rather than use midpoint z.
            fraction=float(np.dot(pos[:2]-a[:2],self.unit)/length); pos[2]=a[2]+fraction*(b[2]-a[2])
            bp=self.rng.choice(bps); attrs={}
            if bp.has_attribute('color'):
                colors=list(bp.get_attribute('color').recommended_values)
                if colors: attrs['color']=self.rng.choice(colors); bp.set_attribute('color',attrs['color'])
            if bp.has_attribute('is_invincible'): bp.set_attribute('is_invincible','true')
            actor=None
            for height in ((.35,.65,.9) if walker else (.35,.55)):
                p=pos.copy(); p[2]+=height
                tf=self.carla.Transform(loc(self.carla,p),self.carla.Rotation(yaw=math.degrees(math.atan2(move[1],move[0]))))
                actor=self.world.try_spawn_actor(bp,tf)
                if actor is not None: break
            if actor is None: raise SpawnFailure(f'Pair actor {i+1} failed to spawn')
            self.actors.append(actor); self.modes.append(move); self.pair_poses.append(pose_dict(tf)); self.pair_attributes.append(attrs)
        self.actor=self.actors[0]; self.spawn_transform=self.actor.get_transform(); self.attributes=self.pair_attributes[0]
        self.minimum_separation=max(1.0 if walker else 5.0, sum(float(a.bounding_box.extent.x) for a in self.actors)+.45)
        self.parameters.update(direction='approach' if self.approaching else 'separate',actor_kind=self.kind,initial_separation_m=separation,actor_models=[a.type_id for a in self.actors],spawn_poses=self.pair_poses,actor_attributes=self.pair_attributes)

    def start(self):
        for a,u in zip(self.actors,self.modes):
            if self.kind=='walker': a.apply_control(self.carla.WalkerControl(direction=self.carla.Vector3D(float(u[0]),float(u[1]),0.),speed=self.speed,jump=False))
            else:
                a.apply_control(self.carla.VehicleControl(throttle=0.,brake=0.,steer=0.,hand_brake=False))
                a.enable_constant_velocity(self.carla.Vector3D(self.speed,0.,0.))

    def camera_anchor(self):
        center=np.mean([xyz(v) for a in self.actors for v in a.bounding_box.get_world_vertices(a.get_transform())],axis=0)
        return center,np.array([*self.unit,0.])

    def observe(self,snapshot):
        states=[snapshot.find(a.id) for a in self.actors]
        if any(s is None for s in states): raise MotionFailure('Pair actor disappeared')
        tfs=[s.get_transform() for s in states]; positions=[xyz(t.location) for t in tfs]
        verts=[list(a.bounding_box.get_world_vertices(tf)) for a,tf in zip(self.actors,tfs)]
        data={'location':np.mean(positions,axis=0).tolist(),'velocity':np.mean([xyz(s.get_velocity()) for s in states],axis=0).tolist(),'yaw':float(tfs[0].rotation.yaw),'pair_locations':positions,'pair_separation_m':float(np.linalg.norm(np.array(positions[0])[:2]-np.array(positions[1])[:2]))}
        self._individual_vertices=verts
        return data,[v for box in verts for v in box]

    def additional_target_vertices(self):
        return self._individual_vertices

    def motion_quality(self,timeline):
        p=np.array([r['pair_locations'] for r in timeline]); d=np.array([r['pair_separation_m'] for r in timeline]); sign=-1 if self.approaching else 1
        expected=2*self.speed*self.dt*(self.num_frames-1); change=float(d[-1]-d[0])
        minimum=getattr(self,'minimum_separation',1.0 if self.kind=='walker' else 5.0)
        progress=[float((p[-1,i,:2]-p[0,i,:2])@u) for i,u in enumerate(self.modes)]
        lateral=[float(np.max(np.abs((p[:,i,0]-p[0,i,0])*u[1]-(p[:,i,1]-p[0,i,1])*u[0]))) for i,u in enumerate(self.modes)]
        # Reject crossing / overlap, direction reversals, stalls and route drift.
        order=(p[:,1,:2]-p[:,0,:2])@self.unit
        if not .65*expected<=sign*change<=1.35*expected or d.min()<minimum or order.min()<minimum or min(progress)<.30*expected or max(lateral)>.65 or np.min(sign*np.diff(d))<-.10:
            raise MotionFailure(f'Relative distance invalid: delta={change:.2f}, min={d.min():.2f}, progress={progress}')
        return {'displacement_m':float(np.mean(progress)),'mean_speed_mps':float(np.mean(progress)/(timeline[-1]['timestamp']-timeline[0]['timestamp'])),'pair_distance_change_m':change,'minimum_pair_distance_m':float(d.min()),'pair_forward_displacements_m':progress}

    def cleanup(self):
        errors=[]
        for a in reversed(getattr(self,'actors',[])):
            try:
                if self.kind=='vehicle': a.disable_constant_velocity()
            except Exception as exc: errors.append(exc)
            finally:
                try: a.destroy()
                except Exception as exc: errors.append(exc)
        self.actors=[]; self.actor=None
        if errors: raise RuntimeError(f'Pair cleanup failed: {errors}')


class CollisionScenario(ActionSession):
    """Drive one vehicle into a stationary actor and require a recorded collision event."""

    target_kind = "vehicle"

    def spawn(self):
        self.actors = []
        self.sensor = None
        self.events = []
        start, end = np.asarray(self.scene["driving"], dtype=float)[[0, -1]]
        self.unit = unit_xy(start, end)
        forward = np.array([*self.unit, 0.0])
        length = float(np.linalg.norm((end - start)[:2]))
        if length < 20:
            raise SpawnFailure("Collision scenario requires a road route of at least 20 m")
        center = (start + end) / 2
        self.speed = self.rng.uniform(*self.spec.speed)
        blueprints = self.world.get_blueprint_library()
        vehicles = [bp for bp in blueprints.filter("vehicle.*")
                    if bp.has_attribute("number_of_wheels") and bp.get_attribute("number_of_wheels").as_int() == 4
                    and not any(x in bp.id.lower() for x in ("truck", "bus", "sprinter", "carlacola", "t2"))]
        targets = vehicles if self.target_kind == "vehicle" else list(blueprints.filter("walker.pedestrian.*"))
        if not vehicles or not targets:
            raise SpawnFailure("No compatible collision actors found")
        self.rng.shuffle(vehicles)
        self.rng.shuffle(targets)
        vehicle = getattr(self, "appearance_blueprint", vehicles[0])
        yaw = math.degrees(math.atan2(self.unit[1], self.unit[0]))
        offsets = (-6.0, 1.5) if self.target_kind == "walker" else (-6.0, 2.5)
        for index, (blueprint, offset) in enumerate(zip((vehicle, targets[0]), offsets)):
            position = center + offset * forward
            position[2] += 0.35 if index == 0 or self.target_kind == "vehicle" else 0.65
            angle = yaw if index == 0 or self.target_kind == "vehicle" else yaw + 90
            transform = self.carla.Transform(loc(self.carla, position), self.carla.Rotation(yaw=angle))
            actor = self.world.try_spawn_actor(blueprint, transform)
            if actor is None:
                raise SpawnFailure(f"Collision actor {index + 1} failed to spawn")
            self.actors.append(actor)
        self.actor, self.target = self.actors
        # Cache actor-local geometry. Snapshot transforms still move each box every frame.
        self._capture_bboxes = [actor.bounding_box for actor in self.actors]
        self.spawn_transform = self.actor.get_transform()
        bp = blueprints.find("sensor.other.collision")
        self.sensor = self.world.spawn_actor(bp, self.carla.Transform(), attach_to=self.actor)
        if self.sensor is None:
            raise SpawnFailure("Collision sensor could not be attached")
        self.sensor.listen(lambda event: self.events.append({
            "frame": int(event.frame), "other_actor_id": int(event.other_actor.id),
            "normal_impulse": xyz(event.normal_impulse),
        }))
        self.parameters.update(actor_models=[actor.type_id for actor in self.actors],
                               target_kind=self.target_kind, actuator="prescribed_local_velocity",
                               manual_visual_review=True)
        if self.target_kind == "walker":
            self.parameters.update(capture_variant="walker_collision_close_v1",
                                   initial_route_offsets_m=list(offsets), camera_distance_m=[8.5, 10.5])

    def start(self):
        self.actor.apply_control(self.carla.VehicleControl(throttle=0., brake=0., steer=0., hand_brake=False))
        if self.target_kind == "vehicle":
            self.target.apply_control(self.carla.VehicleControl(throttle=0., brake=1., hand_brake=True))
        else:
            self.target.apply_control(self.carla.WalkerControl(
                direction=self.carla.Vector3D(float(self.unit[0]), float(self.unit[1]), 0.), speed=0., jump=False))
        self.set_vehicle_speed(self.speed)

    def before_frame(self, index):
        if self.constant_velocity and any(e["other_actor_id"] == self.target.id for e in self.events):
            self.actor.disable_constant_velocity()
            self.constant_velocity = False

    def camera_anchor(self):
        positions = np.array([xyz(actor.get_transform().location) for actor in self.actors])
        return positions.mean(axis=0), np.array([*self.unit, 0.])

    def camera_distance(self):
        return (8.5, 10.5) if self.target_kind == "walker" else super().camera_distance()

    def observe(self, snapshot):
        states = [snapshot.find(actor.id) for actor in self.actors]
        if any(state is None for state in states):
            raise MotionFailure("A collision actor disappeared")
        transforms = [state.get_transform() for state in states]
        positions = [xyz(tf.location) for tf in transforms]
        boxes = [list(box.get_world_vertices(tf)) for box, tf in zip(self._capture_bboxes, transforms)]
        self._individual_vertices = boxes
        return {"location": positions[0], "velocity": xyz(states[0].get_velocity()),
                "yaw": float(transforms[0].rotation.yaw), "pair_locations": positions,
                "pair_separation_m": float(np.linalg.norm(np.array(positions[0]) - positions[1]))}, [v for b in boxes for v in b]

    def additional_target_vertices(self):
        return self._individual_vertices

    def motion_quality(self, timeline):
        first, last = timeline[0]["frame"], timeline[-1]["frame"]
        positions = np.asarray([row["pair_locations"] for row in timeline])
        events = [event for event in self.events
                  if event["other_actor_id"] == self.target.id and first + 3 <= event["frame"] <= last - 3]
        if not events:
            observed = [(event["frame"], event["other_actor_id"]) for event in self.events]
            separation = np.linalg.norm(positions[:, 0] - positions[:, 1], axis=1)
            raise MotionFailure(f"No collision with the target actor during the recorded interval; "
                                f"valid frames={first + 3}..{last - 3}, target={self.target.id}, "
                                f"events={observed}, models={self.parameters.get('actor_models', [])}, "
                                f"min_center_distance={separation.min():.2f} m")
        progress = float((positions[-1, 0, :2] - positions[0, 0, :2]) @ self.unit)
        if progress < 0.8:
            raise MotionFailure(f"Collision vehicle did not approach: displacement={progress:.2f} m")
        event = min(events, key=lambda item: item["frame"])
        return {"displacement_m": progress, "mean_speed_mps": progress / (timeline[-1]["timestamp"] - timeline[0]["timestamp"]),
                "collision_frame": event["frame"], "collision_frame_index": event["frame"] - first,
                "collision_impulse": event["normal_impulse"], "collision_target_id": event["other_actor_id"]}

    def cleanup(self):
        try:
            if self.sensor is not None:
                try:
                    self.sensor.stop()
                finally:
                    self.sensor.destroy()
        finally:
            try:
                if self.constant_velocity and self.actor is not None:
                    self.actor.disable_constant_velocity()
            finally:
                for actor in reversed(self.actors):
                    actor.destroy()
                self.actors = []
                self.actor = None


class VehicleCollision(CollisionScenario):
    target_kind = "vehicle"


class VehiclePedestrianCollision(CollisionScenario):
    target_kind = "walker"


class RollingCylinder(ActionSession):
    """A horizontal barrel rolls under simulator physics after a velocity pulse."""

    def spawn(self):
        blueprints = sorted(self.world.get_blueprint_library().filter('static.prop.barrel*'), key=lambda bp: bp.id)
        if not blueprints:
            raise RuntimeError('Rolling cylinder requires a static.prop.barrel blueprint')
        a, b = np.asarray(self.scene['driving'], dtype=float)[[0, -1]]
        self.unit = unit_xy(a, b)
        center = (a + b) / 2
        yaw = math.degrees(math.atan2(self.unit[1], self.unit[0]))
        transform = self.carla.Transform(loc(self.carla, center + [0, 0, .65]),
                                         self.carla.Rotation(yaw=yaw, roll=90.))
        self.actor = self.world.try_spawn_actor(self.rng.choice(blueprints), transform)
        if self.actor is None:
            raise SpawnFailure('Could not spawn the rolling barrel')
        self.spawn_transform = self.actor.get_transform()
        self.speed = self.rng.uniform(*self.spec.speed)
        self.actor.set_simulate_physics(True)
        self.actor.set_enable_gravity(True)
        self.parameters.update(actuator='physics_velocity_pulse', launch_frame=4, manual_visual_review=True)

    def start(self):
        pass

    def before_frame(self, index):
        if index == 4:
            side = np.array([-self.unit[1], self.unit[0]])
            radius = max(.15, float(self.actor.bounding_box.extent.x))
            rate = math.degrees(self.speed / radius)
            self.actor.set_target_velocity(self.carla.Vector3D(float(self.unit[0] * self.speed),
                                                                float(self.unit[1] * self.speed), 0.))
            self.actor.set_target_angular_velocity(self.carla.Vector3D(float(-side[0] * rate),
                                                                        float(-side[1] * rate), 0.))
            self.parameters['launch_rate_deg_s'] = rate

    def camera_lead(self):
        return self.speed * self.dt * self.num_frames * .35

    def observe(self, snapshot):
        state = snapshot.find(self.actor.id)
        if state is None:
            raise MotionFailure('Rolling barrel disappeared')
        transform = state.get_transform()
        direction = transform.get_forward_vector()
        data = {'location': xyz(transform.location), 'velocity': xyz(state.get_velocity()),
                'yaw': float(transform.rotation.yaw), 'roll': float(transform.rotation.roll),
                'pitch': float(transform.rotation.pitch), 'radial_direction': xyz(direction)}
        return data, self.actor.bounding_box.get_world_vertices(transform)

    def motion_quality(self, timeline):
        positions = np.asarray([row['location'] for row in timeline])
        direction = np.asarray([row['radial_direction'] for row in timeline])
        norm = np.linalg.norm(direction, axis=1)
        if np.any(norm < .9):
            raise MotionFailure('Invalid barrel orientation')
        direction = direction / norm[:, None]
        steps = np.degrees(np.arccos(np.clip(np.sum(direction[1:] * direction[:-1], axis=1), -1, 1)))
        rotation = float(steps.sum())
        forward = float((positions[-1, :2] - positions[0, :2]) @ self.unit)
        vertical = float(np.ptp(positions[:, 2]))
        if forward < .7 or rotation < 90 or vertical > 1.2:
            raise MotionFailure(f'Barrel roll invalid: forward={forward:.2f}, rotation={rotation:.1f}, vertical={vertical:.2f}')
        duration = timeline[-1]['timestamp'] - timeline[0]['timestamp']
        return {'displacement_m': forward, 'mean_speed_mps': forward / duration,
                'accumulated_rotation_deg': rotation, 'vertical_range_m': vertical}


class VehicleScattersObjects(ActionSession):
    """A moving car hits several physical props during the recorded clip."""

    def spawn(self):
        self.actors, self.props, self.events = [], [], []
        self.sensor = None
        a, b = np.asarray(self.scene['driving'], dtype=float)[[0, -1]]
        self.unit = unit_xy(a, b)
        forward = np.array([*self.unit, 0.])
        side = np.array([-self.unit[1], self.unit[0], 0.])
        center = (a + b) / 2
        yaw = math.degrees(math.atan2(self.unit[1], self.unit[0]))
        library = self.world.get_blueprint_library()
        vehicles = [bp for bp in library.filter('vehicle.*') if bp.has_attribute('number_of_wheels')
                    and bp.get_attribute('number_of_wheels').as_int() == 4
                    and not any(part in bp.id.lower() for part in ('truck', 'bus', 'sprinter', 'carlacola', 't2'))]
        props = list(library.filter('static.prop.trafficcone*'))
        if not vehicles or not props:
            raise RuntimeError('Object scattering requires a car and static.prop.trafficcone blueprints')
        vehicle_tf = self.carla.Transform(loc(self.carla, center - forward * 8 + [0, 0, .4]),
                                          self.carla.Rotation(yaw=yaw))
        vehicle = self.rng.choice(vehicles)
        self.actor = self.world.try_spawn_actor(getattr(self, 'appearance_blueprint', vehicle), vehicle_tf)
        if self.actor is None:
            raise SpawnFailure('Could not spawn the scattering vehicle')
        self.actors.append(self.actor)
        self.spawn_transform = self.actor.get_transform()
        for along, across in ((0., -.65), (0., .0), (0., .65), (.85, -.35), (.85, .35)):
            position = center + along * forward + across * side + [0, 0, .18]
            transform = self.carla.Transform(loc(self.carla, position), self.carla.Rotation(yaw=yaw))
            prop = self.world.try_spawn_actor(self.rng.choice(props), transform)
            if prop is None:
                raise SpawnFailure('Could not spawn all scattering objects')
            self.props.append(prop)
            self.actors.append(prop)
            prop.set_simulate_physics(True)
            prop.set_enable_gravity(True)
        # Cache local geometry, then project it with the current snapshot on every frame.
        self._capture_bboxes = [actor.bounding_box for actor in self.actors]
        self.speed = self.rng.uniform(*self.spec.speed)
        self.sensor = self.world.spawn_actor(library.find('sensor.other.collision'), self.carla.Transform(), attach_to=self.actor)
        self.sensor.listen(lambda event: self.events.append({'frame': int(event.frame),
                           'other_actor_id': int(event.other_actor.id), 'normal_impulse': xyz(event.normal_impulse)}))
        self.parameters.update(actor_models=[actor.type_id for actor in self.actors],
                               actuator='prescribed_vehicle_velocity', manual_visual_review=True)

    def start(self):
        self.actor.apply_control(self.carla.VehicleControl(throttle=0., brake=0., steer=0., hand_brake=False))
        self.set_vehicle_speed(self.speed)

    def camera_anchor(self):
        positions = np.asarray([xyz(actor.get_transform().location) for actor in self.actors])
        return positions.mean(axis=0) + np.array([*self.unit, 0.]) * 1.5, np.array([*self.unit, 0.])

    def observe(self, snapshot):
        states = [snapshot.find(actor.id) for actor in self.actors]
        if any(state is None for state in states):
            raise MotionFailure('A scattering actor disappeared')
        transforms = [state.get_transform() for state in states]
        boxes = [box.get_world_vertices(transform) for box, transform in zip(self._capture_bboxes, transforms)]
        self._appearance_boxes = boxes[:1] if hasattr(self, 'appearance_blueprint') else ()
        vertices = [vertex for box in boxes for vertex in box]
        return {'location': xyz(transforms[0].location), 'velocity': xyz(states[0].get_velocity()),
                'yaw': float(transforms[0].rotation.yaw),
                'prop_locations': [xyz(transform.location) for transform in transforms[1:]]}, vertices

    def additional_target_vertices(self):
        return self._appearance_boxes

    def motion_quality(self, timeline):
        first, last = timeline[0]['frame'], timeline[-1]['frame']
        prop_ids = {actor.id for actor in self.props}
        hits = [event for event in self.events if event['other_actor_id'] in prop_ids
                and first + 3 <= event['frame'] <= last - 5]
        if not hits:
            raise MotionFailure('No recorded collision with a scattering object')
        positions = np.asarray([row['prop_locations'] for row in timeline])
        event = min(hits, key=lambda item: item['frame'])
        impact_index = event['frame'] - first
        baseline = positions[max(0, impact_index - 1), :, :2]
        pre_impact = np.linalg.norm(positions[:max(1, impact_index - 1), :, :2] - positions[0, :, :2], axis=2)
        if float(pre_impact.max()) > .25:
            raise MotionFailure('Scattering objects moved before the collision')
        moved = np.linalg.norm(positions[-1, :, :2] - baseline, axis=1)
        if np.count_nonzero(moved >= .3) < 2:
            raise MotionFailure(f'Fewer than two objects moved sufficiently: {moved.tolist()}')
        return {'collision_frame': event['frame'], 'collision_frame_index': event['frame'] - first,
                'collision_target_id': event['other_actor_id'], 'collision_impulse': event['normal_impulse'],
                'objects_moved': int(np.count_nonzero(moved >= .3)), 'object_displacements_m': moved.tolist()}

    def cleanup(self):
        try:
            if self.sensor is not None:
                try:
                    self.sensor.stop()
                finally:
                    self.sensor.destroy()
        finally:
            try:
                if self.constant_velocity and self.actor is not None:
                    self.actor.disable_constant_velocity()
            finally:
                for actor in reversed(self.actors):
                    actor.destroy()
                self.actors = []
                self.actor = None


class DroneBase(ActionSession):
    """通过 AirSim 逐帧设置多旋翼位姿，轨迹使用相对于采集区域的 NED 坐标。"""

    airsim_host = "127.0.0.1"
    airsim_port = 41451

    def start(self):
        pass

    def _bind(self):
        try:
            import airsim
        except ImportError as exc:
            raise RuntimeError(f"Drone actions need the airsim package: {exc}") from exc
        actors = [a for a in self.world.get_actors() if a.type_id == "airsim.drone"]
        if len(actors) != 1:
            raise RuntimeError("Drone collection requires one airsim.drone actor in Multirotor mode")
        self.actor = actors[0]
        self._airsim = airsim
        try:
            self.air = airsim.MultirotorClient(ip=self.airsim_host, port=self.airsim_port, timeout_value=10)
            if not self.air.ping():
                raise RuntimeError("AirSim RPC ping returned false")
        except Exception as exc:
            raise RuntimeError(f"AirSim RPC unavailable at {self.airsim_host}:{self.airsim_port}: {exc}") from exc

    def _coordinate_offset(self, transform):
        carla_pos = transform.location
        air_pos = self.air.simGetVehiclePose().position
        return (carla_pos.x - air_pos.x_val, carla_pos.y - air_pos.y_val,
                carla_pos.z + air_pos.z_val)

    def teleport(self, pos_ned, q):
        pose = self._airsim.Pose(
            self._airsim.Vector3r(pos_ned[0], pos_ned[1], pos_ned[2]), q)
        self._apply_pose(pose)
        # 传送后给 CARLA 两个同步帧刷新机身变换。
        self.world.tick(30.0)
        self.world.tick(30.0)
        self.spawn_transform = self.actor.get_transform()
        self.ue_offset = self._coordinate_offset(self.spawn_transform)

    def spawn(self):
        self._bind()
        self.world.tick(30.0)
        self.ue_offset = self._coordinate_offset(self.actor.get_transform())
        # 把源模块的随机轨迹放在采集计划指派的路段，以保留按场景划分的语义。
        x, y, z = np.mean(self.scene[self.spec.route], axis=0)
        ox, oy, oz = self.ue_offset
        self.ned_origin = (x - ox, y - oy, oz - z)
        self.parameters["scene_origin_ue"] = [float(x), float(y), float(z)]
        self._plan()

    def _plan(self):
        raise NotImplementedError

    def trajectory_pose(self, index):
        raise NotImplementedError

    def analytic_state(self, index):
        raise NotImplementedError

    def _apply_pose(self, pose, ignore_collision=True):
        x, y, z = self.ned_origin
        p = pose.position
        position = self._airsim.Vector3r(float(p.x_val + x), float(p.y_val + y), float(p.z_val + z))
        self.air.simSetVehiclePose(self._airsim.Pose(position, pose.orientation), ignore_collision)

    def before_frame(self, index):
        self._apply_pose(self.trajectory_pose(index))
        self._last_idx = index

    def ue_xyz(self, pos_ned):
        x, y, z = self.ned_origin
        ox, oy, oz = self.ue_offset
        return (float(ox + x + pos_ned[0]), float(oy + y + pos_ned[1]), float(oz - z - pos_ned[2]))

    def synthetic_box(self, center_ue, e_h=0.275, e_v=0.35):
        # 合成包围盒 8 顶点：水平 ±0.275m、竖直 ±0.35m（斜视角投影后仍高于 40px 下限）；
        # pawn 原生盒约 1.4m，是视觉机身的 3 倍，会让取景过远
        px, py, pz = center_ue
        return [self.carla.Location(x=px+sx, y=py+sy, z=pz+sz)
                for sx in (-e_h, e_h) for sy in (-e_h, e_h) for sz in (-e_v, e_v)]

    def observe(self, snapshot):
        # 覆写基类：无人机位姿完全由解析公式给定——pawn 的 CARLA 变换同步存在竞态
        # （部分帧仍显示地面出生点，误差可达 15m），故位置/速度/朝向直接取解析真值
        pos_ned, vel, yaw = self.analytic_state(getattr(self, '_last_idx', 0))
        center = self.ue_xyz(pos_ned)
        return ({'location': list(center), 'velocity': list(vel), 'yaw': float(yaw)},
                self.synthetic_box(center))

    def camera_anchor(self):
        positions = np.array([self.analytic_state(i)[0] for i in range(self.num_frames)])
        center = np.array(self.ue_xyz((positions.min(axis=0) + positions.max(axis=0)) * 0.5))
        yaw = self.analytic_state(0)[2]
        forward = np.array([math.cos(math.radians(yaw)), math.sin(math.radians(yaw)), 0.0])
        return center, forward

    def cleanup(self):
        # SimpleFlight 机身由模拟器管理。
        self.actor = None
        air = getattr(self, "air", None)
        if air is not None:
            self.air = None
            air.client.close()


class DroneAscent(DroneBase):
    """AirSim multirotor vertical ascent on the pre-existing SimpleFlight drone."""

    def _plan(self):
        # 航向角 0~360 均匀随机：只决定机身朝向与相机水平朝向，不影响垂直轨迹
        self.yaw = self.rng.uniform(0.0, 360.0)
        # 朝向水平单位向量：describe() 通用路径需要 route_direction_xy 字段；
        # 垂直动作水平不位移，它记录的是上升柱所在的机身水平朝向
        self.unit = np.array([math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))])
        # 爬升速度从 spec.speed 抽样：(0.8,1.8)m/s——低速可辨识，与 hover(≈0)/
        # translation(纯水平) 拉开类别距离；self.speed 链式同步赋值对齐 describe 字段语义
        self.speed = self.climb = self.rng.uniform(*self.spec.speed)
        # 起始高度相对于采集区域的参考地面。spec.height 用于相机高度。
        self.agl_low = self.rng.uniform(2.5, 4.0)
        # 水平位置 ±8m 随机：与 translation 同款，防 300 段共享同一根垂直柱
        self.start_xy = (self.rng.uniform(-8.0, 8.0), self.rng.uniform(-8.0, 8.0))
        # 期望净爬升 = 爬速 × 录制时长：判据与相机锚点共用这一个期望值
        self.expected_climb = self.climb * (self.num_frames-1) * self.dt
        # 朝向四元数（绕 z 轴半角公式）：上升全程机身朝向不变
        self._q = _compose_q(self._airsim, self.yaw)
        # 传送到起始高度开始录制（ignore_collision=True 解除上一样本卡墙状态）
        self.teleport((self.start_xy[0], self.start_xy[1], -self.agl_low), self._q)
        # 全部随机决策写入 parameters 留档；manual_visual_review=True=无人机类必须人工抽帧目检
        self.parameters.update(actuator='procedural_sim_set_pose', heading_deg=round(self.yaw, 2),
                               climb_mps=round(self.climb, 2), agl_low_m=round(self.agl_low, 2),
                               expected_climb_m=round(self.expected_climb, 2),
                               start_xy=[round(v, 2) for v in self.start_xy],
                               manual_visual_review=True)

    def trajectory_pose(self, index):
        # 第 index 帧高度 = 起始 AGL + 爬速 × 已录时长；水平位置与朝向全程不变（纯垂直上升）
        z_ned = -(self.agl_low + self.climb * index * self.dt)
        return self._airsim.Pose(
            self._airsim.Vector3r(self.start_xy[0], self.start_xy[1], z_ned), self._q)

    def analytic_state(self, index):
        # 观测真值：z 解析可得；速度=(0,0,+climb)——UE z 轴向上为正、NED 向下为负故取反号
        pos = (self.start_xy[0], self.start_xy[1],
               -(self.agl_low + self.climb * index * self.dt))
        return pos, (0.0, 0.0, self.climb), self.yaw

    def motion_quality(self, timeline):
        # 净爬升判据：首尾 UE z 差落在期望爬升的 0.6~1.4 倍内
        # （与 ActionSession 位移判据同比例纪律，阈值不放宽）
        z = np.array([r['location'][2] for r in timeline], dtype=float)
        climb = float(z[-1] - z[0])
        if not .6*self.expected_climb <= climb <= 1.4*self.expected_climb:
            raise MotionFailure(f'Drone ascent displacement invalid: '
                                f'climb={climb:.2f}, expected={self.expected_climb:.2f}')
        # 水平漂移判据：垂直动作全程水平偏移 ≤0.75m（相对首帧；基类 max(.75,.15×期望)
        # 的期望是爬升高度、会太松，垂直类必须更严才能与 hover/translation 区分。
        # 参考点必须取首帧而非 start_xy：timeline 位置是 UE 坐标、start_xy 是 NED，
        # 直接相减会恒定混入 ue_offset（实测水平偏移 ≈37m，首轮试采 drift=37.00 的根因）
        p = np.array([r['location'][:2] for r in timeline], dtype=float)
        drift = float(np.max(np.linalg.norm(p - p[0], axis=1)))
        if drift > 0.75:
            raise MotionFailure(f'Drone ascent lateral drift invalid: {drift:.2f}')
        # 返回键名与 displacement_stats 同结构，保证描述文件字段向下兼容
        return {'displacement_m': climb,
                'mean_speed_mps': climb/(timeline[-1]['timestamp']-timeline[0]['timestamp']),
                'lateral_displacement_m': drift,
                'expected_climb_m': round(self.expected_climb, 2)}


def _q_mul(a, b):
    """Hamilton 四元数乘法，(w,x,y,z) 顺序：a⊗b 表示先施加 b（机体局部旋转）、
    再叠加 a（外部旋转）——世界系组合姿态的标准顺序。"""
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return (w1*w2 - x1*x2 - y1*y2 - z1*z2,
            w1*x2 + x1*w2 + y1*z2 - z1*y2,
            w1*y2 - x1*z2 + y1*w2 + z1*x2,
            w1*z2 + x1*y2 - y1*x2 + z1*w2)


def _compose_q(airsim, yaw_deg, pitch_deg=0.0, roll_deg=0.0):
    """组合姿态四元数（AirSim NED 系）：q = q_yaw(z) ⊗ q_pitch(y) ⊗ q_roll(x)。

    符号约定（NED 右手系推导）：正 pitch = 机头上仰（绕 +y 把机头 +x 转向 −z，
    NED 里 −z 即上方），负 pitch = 机头前倾/下俯；正 roll = 右翼下沉（绕 +x
    把右翼 +y 转向 +z）。"""
    # 三轴各自的标准"半角"四元数（绕单位轴旋转 θ 的四元数 = (cos θ/2, 轴×sin θ/2)）
    cy, sy = math.cos(math.radians(yaw_deg)*0.5), math.sin(math.radians(yaw_deg)*0.5)
    cp, sp = math.cos(math.radians(pitch_deg)*0.5), math.sin(math.radians(pitch_deg)*0.5)
    cr, sr = math.cos(math.radians(roll_deg)*0.5), math.sin(math.radians(roll_deg)*0.5)
    # 先滚转（最内层机体轴），再俯仰，最后偏航：q = qy ⊗ qp ⊗ qr
    w, x, y, z = _q_mul(_q_mul((cy, 0.0, 0.0, sy), (cp, 0.0, sp, 0.0)), (cr, sr, 0.0, 0.0))
    return airsim.Quaternionr(x_val=x, y_val=y, z_val=z, w_val=w)


class DroneAccelerating(DroneBase):
    """无人机加速飞行：沿直线从低速匀加速到高速（与 translation 恒速的类别区分：速度单调增）。"""

    def _plan(self):
        self.yaw = self.rng.uniform(0.0, 360.0)
        self.unit = np.array([math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))])
        # 初速 (0.3,0.8)m/s：显著低于 translation 的巡航区间下沿，"从慢开始"
        self.speed = self.v0 = self.rng.uniform(*self.spec.speed)
        # 加速度 (0.5,1.0)m/s²：2 秒末速 = v0+aT ∈ (1.3,2.8)，末速最高不超过 vehicle 巡航量级
        self.accel = self.rng.uniform(0.5, 1.0)
        # 期望位移 = v0·T + ½a·T²：判据与轨迹共用
        self.expected_s = self.v0*(self.num_frames-1)*self.dt + 0.5*self.accel*(self.num_frames-1)**2*self.dt**2
        self.agl = self.rng.uniform(2.5, 4.0)
        self.start_xy = (self.rng.uniform(-8.0, 8.0), self.rng.uniform(-8.0, 8.0))
        self._q = _compose_q(self._airsim, self.yaw)
        self.teleport((self.start_xy[0], self.start_xy[1], -self.agl), self._q)
        self.parameters.update(actuator='procedural_sim_set_pose', heading_deg=round(self.yaw, 2),
                               v0_mps=round(self.v0, 2), accel_mps2=round(self.accel, 2),
                               expected_s_m=round(self.expected_s, 2), agl_m=round(self.agl, 2),
                               start_xy=[round(v, 2) for v in self.start_xy],
                               manual_visual_review=True)

    def trajectory_pose(self, index):
        # 匀加速位移公式 s(t) = v0·t + ½a·t²（沿主方向直线）
        t = index * self.dt
        s = self.v0*t + 0.5*self.accel*t*t
        return self._airsim.Pose(
            self._airsim.Vector3r(self.start_xy[0]+self.unit[0]*s,
                                  self.start_xy[1]+self.unit[1]*s, -self.agl),
            self._q)

    def analytic_state(self, index):
        # 速度真值 v(t) = v0 + a·t（沿主方向）
        t = index * self.dt
        s = self.v0*t + 0.5*self.accel*t*t
        v = self.v0 + self.accel*t
        return (self.start_xy[0]+self.unit[0]*s, self.start_xy[1]+self.unit[1]*s, -self.agl), \
            (self.unit[0]*v, self.unit[1]*v, 0.0), self.yaw

    def motion_quality(self, timeline):
        # 位移判据：0.6~1.4 × 匀加速期望
        p = np.array([r['location'][:2] for r in timeline], dtype=float)
        prog = float((p[-1]-p[0]) @ self.unit)
        if not .6*self.expected_s <= prog <= 1.4*self.expected_s:
            raise MotionFailure(f'Drone accelerating displacement invalid: {prog:.2f} vs {self.expected_s:.2f}')
        # 速度增量判据（类别核心）：末速−初速落在 a·T 的 0.7~1.3 倍——真的在加速；
        # timeline 速度是解析真值，取主方向投影算增量
        v = np.array([r['velocity'] for r in timeline], dtype=float)[:, :2] @ self.unit
        dv = float(v[-1] - v[0])
        expect_dv = self.accel * (self.num_frames-1) * self.dt
        if not .7*expect_dv <= dv <= 1.3*expect_dv:
            raise MotionFailure(f'Drone accelerating dv invalid: {dv:.2f} vs {expect_dv:.2f}')
        # 单调性：速度序列非降（允许数值噪声 5%）——加速不许中途减速
        if float(np.min(np.diff(v))) < -0.05*expect_dv:
            raise MotionFailure('Drone accelerating speed not monotonic')
        # 横向漂移 ≤0.75m
        lat = float(np.max(np.abs((p[:,0]-p[0,0])*self.unit[1] - (p[:,1]-p[0,1])*self.unit[0])))
        if lat > 0.75:
            raise MotionFailure(f'Drone accelerating lateral drift invalid: {lat:.2f}')
        return {'displacement_m': prog, 'mean_speed_mps': prog/(timeline[-1]['timestamp']-timeline[0]['timestamp']),
                'lateral_displacement_m': lat, 'dv_mps': round(dv, 2),
                'expected_s_m': round(self.expected_s, 2)}


class DroneBarrelRoll(DroneBase):
    """无人机桶滚：直线前飞中绕机身纵轴匀速横滚一周（320-400° 随机总滚转）。

    类别特征 = 机身滚转姿态动画（roll 连续增大、位置仍沿直线恒高前进）——
    与 yaw_spin（偏航旋转、原地）的区分：滚转绕纵轴、位置前移。"""

    def _plan(self):
        self.yaw = self.rng.uniform(0.0, 360.0)
        self.unit = np.array([math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))])
        # 前飞速度 (1.0,1.6)m/s：慢速前进，突出滚转姿态（快飞会喧宾夺主）
        self.speed = self.rng.uniform(*self.spec.speed)
        # 总滚转 (320,400)°：约一整圈（±离散随机），40 帧内 8-10°/帧 视觉平滑连续
        self.total_roll = self.rng.uniform(320.0, 400.0)
        # 滚转方向 ±随机（左滚/右滚各半）
        self.spin = 1.0 if self.rng.random() < 0.5 else -1.0
        # AGL (2.6,3.6)m：滚转需要高度余量（机身倒扣阶段视觉上不下坠）
        self.agl = self.rng.uniform(2.6, 3.6)
        self.start_xy = (self.rng.uniform(-8.0, 8.0), self.rng.uniform(-8.0, 8.0))
        self.teleport((self.start_xy[0], self.start_xy[1], -self.agl),
                      _compose_q(self._airsim, self.yaw))
        self.parameters.update(actuator='procedural_sim_set_pose', heading_deg=round(self.yaw, 2),
                               speed_mps=round(self.speed, 2),
                               total_roll_deg=round(self.total_roll*self.spin, 1),
                               agl_m=round(self.agl, 2),
                               start_xy=[round(v, 2) for v in self.start_xy],
                               manual_visual_review=True)

    def _attitude(self, index):
        # 姿态真值：roll 线性匀速增大（首帧 0°，末帧 = 总滚转）；pitch 恒 0
        roll = self.spin*self.total_roll*(index*self.dt)/((self.num_frames-1)*self.dt)
        return (0.0, roll)

    def trajectory_pose(self, index):
        # 位置 = 起点 + 前飞匀速直线（恒高）；姿态 = yaw ⊗ 滚转 roll
        t = index*self.dt
        pitch, roll = self._attitude(index)
        return self._airsim.Pose(
            self._airsim.Vector3r(self.start_xy[0]+self.unit[0]*self.speed*t,
                                  self.start_xy[1]+self.unit[1]*self.speed*t, -self.agl),
            _compose_q(self._airsim, self.yaw, pitch, roll))

    def analytic_state(self, index):
        # 观测真值：匀速直线（速度恒定），yaw 恒定（滚转不进 yaw 字段）
        t = index*self.dt
        return (self.start_xy[0]+self.unit[0]*self.speed*t,
                self.start_xy[1]+self.unit[1]*self.speed*t, -self.agl), \
            (self.unit[0]*self.speed, self.unit[1]*self.speed, 0.0), self.yaw

    def observe(self, snapshot):
        # 覆写基类：附加 roll 姿态真值（判据校验滚转动画真的逐帧执行了）
        pos_ned, vel, yaw = self.analytic_state(getattr(self, '_last_idx', 0))
        center = self.ue_xyz(pos_ned)
        pitch, roll = self._attitude(getattr(self, '_last_idx', 0))
        data = {'location': list(center), 'velocity': list(vel), 'yaw': float(yaw),
                'pitch_deg': round(float(pitch), 2), 'roll_deg': round(float(roll), 2)}
        return data, self.synthetic_box(center)

    def motion_quality(self, timeline):
        # 累计滚转判据（类别核心）：逐帧 roll 差绝对值求和 ≥0.85×总设定——真的滚了一周
        rolls = np.array([r['roll_deg'] for r in timeline], dtype=float)
        total = float(np.abs(np.diff(rolls)).sum())
        if total < .85*self.total_roll:
            raise MotionFailure(f'Drone barrel roll rotation invalid: {total:.0f} vs {self.total_roll:.0f}')
        # 前进位移判据：0.6~1.4 × 匀速前飞期望
        p = np.array([r['location'][:2] for r in timeline], dtype=float)
        prog = float((p[-1]-p[0]) @ self.unit)
        expected = self.speed*(self.num_frames-1)*self.dt
        if not .6*expected <= prog <= 1.4*expected:
            raise MotionFailure(f'Drone barrel roll forward invalid: {prog:.2f} vs {expected:.2f}')
        # 高度稳定性 ≤0.4m：桶滚中心沿直线（理想桶滚机身不升降）
        z = np.array([r['location'][2] for r in timeline], dtype=float)
        alt = float(np.max(np.abs(z - z[0])))
        if alt > 0.4:
            raise MotionFailure(f'Drone barrel roll altitude change invalid: {alt:.2f}')
        # 横向漂移 ≤0.5m
        lat = float(np.max(np.abs((p[:,0]-p[0,0])*self.unit[1] - (p[:,1]-p[0,1])*self.unit[0])))
        if lat > 0.5:
            raise MotionFailure(f'Drone barrel roll lateral drift invalid: {lat:.2f}')
        return {'displacement_m': prog, 'mean_speed_mps': self.speed,
                'lateral_displacement_m': lat, 'altitude_change_m': round(alt, 3),
                'total_roll_deg': round(total, 1)}


class DroneDescent(DroneBase):
    """无人机垂直下降：高处匀速降落到安全高度（ascent 的镜像动作）。"""

    def _plan(self):
        # 航向 0~360 随机：决定机身朝向与相机水平视角（与 ascent/translation 同款）
        self.yaw = self.rng.uniform(0.0, 360.0)
        # 朝向水平单位向量：describe() 通用路径需要 route_direction_xy
        self.unit = np.array([math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))])
        # 下降速率从 spec.speed 抽样 (0.8,1.8)m/s：与 ascent 爬速同区间，对称设计
        self.speed = self.climb = self.rng.uniform(*self.spec.speed)
        # 期望下降量 = 速率 × 录制时长：判据与轨迹共用
        self.expected_drop = self.climb * (self.num_frames-1) * self.dt
        # 起始高度由下降量与终点相对参考地面的高度组成。
        self.agl_start = self.expected_drop + self.rng.uniform(2.2, 4.0)
        # 水平起点 ±8m 随机：防共享同一垂直柱（与 ascent 同款）
        self.start_xy = (self.rng.uniform(-8.0, 8.0), self.rng.uniform(-8.0, 8.0))
        # 朝向四元数：下降全程机身朝向不变（绕 z 轴半角公式）
        self._q = _compose_q(self._airsim, self.yaw)
        # 传送到起始高度开始录制
        self.teleport((self.start_xy[0], self.start_xy[1], -self.agl_start), self._q)
        # 全部随机决策留档；无人机类必须人工抽帧目检
        self.parameters.update(actuator='procedural_sim_set_pose', heading_deg=round(self.yaw, 2),
                               descent_mps=round(self.climb, 2), agl_start_m=round(self.agl_start, 2),
                               expected_drop_m=round(self.expected_drop, 2),
                               start_xy=[round(v, 2) for v in self.start_xy],
                               manual_visual_review=True)

    def trajectory_pose(self, index):
        # 第 index 帧高度 = 起始 AGL − 下降速率 × 已录时长（NED z 负=向上，故 z 随时间增大）
        z_ned = -(self.agl_start - self.climb * index * self.dt)
        return self._airsim.Pose(
            self._airsim.Vector3r(self.start_xy[0], self.start_xy[1], z_ned), self._q)

    def analytic_state(self, index):
        # 观测真值：UE 速度 (0,0,−climb)——UE z 向上为正，下降为负
        pos = (self.start_xy[0], self.start_xy[1],
               -(self.agl_start - self.climb * index * self.dt))
        return pos, (0.0, 0.0, -self.climb), self.yaw

    def motion_quality(self, timeline):
        # 净下降量：首尾 UE z 差（下降为正）落在期望的 0.6~1.4 倍内（比例纪律不放宽）
        z = np.array([r['location'][2] for r in timeline], dtype=float)
        drop = float(z[0] - z[-1])
        if not .6*self.expected_drop <= drop <= 1.4*self.expected_drop:
            raise MotionFailure(f'Drone descent displacement invalid: '
                                f'drop={drop:.2f}, expected={self.expected_drop:.2f}')
        # 水平漂移 ≤0.75m（相对首帧；垂直动作必须"垂直"）
        p = np.array([r['location'][:2] for r in timeline], dtype=float)
        drift = float(np.max(np.linalg.norm(p - p[0], axis=1)))
        if drift > 0.75:
            raise MotionFailure(f'Drone descent lateral drift invalid: {drift:.2f}')
        # 终点距离采集区域参考地面至少 2.0 m。
        low = float(z[-1] - self.ue_xyz((0.0, 0.0, 0.0))[2])
        if low < 2.0:
            raise MotionFailure(f'Drone descent too low: {low:.2f}')
        return {'displacement_m': drop,
                'mean_speed_mps': drop/(timeline[-1]['timestamp']-timeline[0]['timestamp']),
                'lateral_displacement_m': drift,
                'final_agl_m': round(low, 2),
                'expected_drop_m': round(self.expected_drop, 2)}


class DroneYawSpin(DroneBase):
    """无人机原地偏航旋转：位置不动、机头匀速旋转（与 hover 的区分：朝向持续变化）。"""

    def _plan(self):
        # 初始航向 0~360 随机：旋转起点
        self.yaw0 = self.rng.uniform(0.0, 360.0)
        self.yaw = self.yaw0
        # self.unit 用初始航向：describe 需要 route_direction_xy；相机 forward 也用它
        self.unit = np.array([math.cos(math.radians(self.yaw0)), math.sin(math.radians(self.yaw0))])
        # 角速度 (60,150)°/s：2 秒转 120~300°——旋转清晰可辨、又不至于糊成一团
        self.omega = self.rng.uniform(60.0, 150.0)
        # spin ±随机（顺/逆时针各半）
        self.spin = 1.0 if self.rng.random() < 0.5 else -1.0
        self.agl = self.rng.uniform(2.5, 4.0)
        self.start_xy = (self.rng.uniform(-8.0, 8.0), self.rng.uniform(-8.0, 8.0))
        self.teleport((self.start_xy[0], self.start_xy[1], -self.agl), _compose_q(self._airsim, self.yaw0))
        self.parameters.update(actuator='procedural_sim_set_pose', heading_deg=round(self.yaw0, 2),
                               omega_dps=round(self.omega*self.spin, 1), agl_m=round(self.agl, 2),
                               start_xy=[round(v, 2) for v in self.start_xy],
                               manual_visual_review=True)

    def trajectory_pose(self, index):
        # 位置恒定 + 航向 = yaw0 + 方向 × 角速度 × 时长
        yaw = self.yaw0 + self.spin * self.omega * index * self.dt
        return self._airsim.Pose(
            self._airsim.Vector3r(self.start_xy[0], self.start_xy[1], -self.agl),
            _compose_q(self._airsim, yaw))

    def analytic_state(self, index):
        # 速度为零（原地）；yaw 真值随时间线性增长
        yaw = self.yaw0 + self.spin * self.omega * index * self.dt
        return (self.start_xy[0], self.start_xy[1], -self.agl), (0.0, 0.0, 0.0), yaw % 360.0

    def motion_quality(self, timeline):
        # 原地判据：全程水平位移 ≤0.35m（旋转不许平移；阈值略宽于 hover 的 0.25——
        # 高帧率下数值噪声一致，旋转类允许微小摆动）
        p = np.array([r['location'][:2] for r in timeline], dtype=float)
        drift = float(np.max(np.linalg.norm(p - p[0], axis=1)))
        if drift > 0.35:
            raise MotionFailure(f'Drone yaw_spin displacement invalid: {drift:.2f}')
        # 对相邻帧的最短角差取绝对值，避免跨越 0° 时高估总转角。
        yaws = np.array([r['yaw'] for r in timeline], dtype=float)
        steps = (np.diff(yaws) + 180.0) % 360.0 - 180.0
        total = float(np.abs(steps).sum())
        expect = self.omega * (self.num_frames-1) * self.dt
        if total < .6*expect:
            raise MotionFailure(f'Drone yaw_spin rotation invalid: {total:.0f} vs {expect:.0f}')
        # 高度稳定性 ≤0.3m
        z = np.array([r['location'][2] for r in timeline], dtype=float)
        alt = float(np.max(np.abs(z - z[0])))
        if alt > 0.3:
            raise MotionFailure(f'Drone yaw_spin altitude change invalid: {alt:.2f}')
        return {'displacement_m': drift, 'mean_speed_mps': 0.0,
                'lateral_displacement_m': drift, 'total_rotation_deg': round(total, 1),
                'altitude_change_m': round(alt, 3)}


class DroneZigzag(DroneBase):
    """无人机之字飞行：主方向匀速前进 + 横向三角波折线摆动（真折线、非平滑波浪）。"""

    def _plan(self):
        # 主航向 0~360 随机：之字平面的朝向
        self.yaw = self.rng.uniform(0.0, 360.0)
        # 主方向（前进）与横方向的 2D 单位向量：横 = 主旋转 90°
        self.unit = np.array([math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))])
        self.side = np.array([-self.unit[1], self.unit[0]])
        # 前进速度 (1.0,2.0)m/s
        self.speed = self.rng.uniform(*self.spec.speed)
        # 横向摆幅上限受固定机位的视野约束。
        self.swing = self.rng.uniform(0.9, 1.8)
        # 横摆周期 (1.0,1.8)s：2 秒录制含 1.1~2 个完整往复 → 至少 2 次折角，之字形成立
        self.period = self.rng.uniform(1.0, 1.8)
        # 起始高度 (2.5,4.0)m；水平起点 ±8m
        self.agl = self.rng.uniform(2.5, 4.0)
        self.start_xy = (self.rng.uniform(-8.0, 8.0), self.rng.uniform(-8.0, 8.0))
        self._q = _compose_q(self._airsim, self.yaw)
        self.teleport((self.start_xy[0], self.start_xy[1], -self.agl), self._q)
        self.parameters.update(actuator='procedural_sim_set_pose', heading_deg=round(self.yaw, 2),
                               speed_mps=round(self.speed, 2), swing_m=round(self.swing, 2),
                               period_s=round(self.period, 2), agl_m=round(self.agl, 2),
                               start_xy=[round(v, 2) for v in self.start_xy],
                               manual_visual_review=True)

    def _lateral(self, t):
        # 横向偏移 = 摆幅 × 三角波（arcsin(sin(x)) 是标准三角波：连续、周期、±1）——
        # 三角波的速度分段恒定、方向突变 = 真折线之字；正弦摆是平滑波浪（视觉特征弱）
        return self.swing * (2.0/math.pi) * math.asin(math.sin(2.0*math.pi*t/self.period))

    def trajectory_pose(self, index):
        t = index * self.dt
        pos = self.start_xy + self.unit*(self.speed*t) + self.side*self._lateral(t)
        return self._airsim.Pose(
            self._airsim.Vector3r(pos[0], pos[1], -self.agl), self._q)

    def analytic_state(self, index):
        # 速度真值 = 主方向恒速 + 横向三角波导数（±4A/P 分段恒定）
        t = index * self.dt
        pos = self.start_xy + self.unit*(self.speed*t) + self.side*self._lateral(t)
        vlat = self.swing * (4.0/self.period) * (1.0 if math.cos(2.0*math.pi*t/self.period) >= 0 else -1.0)
        vel = self.unit*self.speed + self.side*vlat
        return (pos[0], pos[1], -self.agl), (vel[0], vel[1], 0.0), self.yaw

    def motion_quality(self, timeline):
        # 主方向位移判据：0.6~1.4 × 匀速前进期望（主轴是匀速的）
        p = np.array([r['location'][:2] for r in timeline], dtype=float)
        proj = (p - p[0]) @ self.unit
        expected = self.speed * (self.num_frames-1) * self.dt
        if not .6*expected <= float(proj[-1]) <= 1.4*expected:
            raise MotionFailure(f'Drone zigzag forward invalid: {proj[-1]:.2f} vs {expected:.2f}')
        # 横摆幅值守恒：横向投影的峰峰值 ≈ 2×摆幅（0.7~1.3 倍）——之字真的在摆
        lat = (p - p[0]) @ self.side
        span = float(lat.max() - lat.min())
        if not .7*2*self.swing <= span <= 1.3*2*self.swing:
            raise MotionFailure(f'Drone zigzag swing invalid: {span:.2f} vs {2*self.swing:.2f}')
        # 高度稳定性 ≤0.3m：之字是水平面动作
        z = np.array([r['location'][2] for r in timeline], dtype=float)
        alt = float(np.max(np.abs(z - z[0])))
        if alt > 0.3:
            raise MotionFailure(f'Drone zigzag altitude change invalid: {alt:.2f}')
        return {'displacement_m': float(np.linalg.norm(p[-1]-p[0])),
                'mean_speed_mps': float(np.linalg.norm([proj[-1], lat[-1]]))/
                                  (timeline[-1]['timestamp']-timeline[0]['timestamp']),
                'lateral_displacement_m': span, 'altitude_change_m': round(alt, 3),
                'forward_m': round(float(proj[-1]), 2)}


class DroneGroundCrash(DroneBase):
    """Scripted descent, with a fresh AirSim collision required in the clip."""

    def _plan(self):
        road = self.scene[self.spec.route]
        index = self.rng.randrange(len(road) // 4, max(len(road) // 4 + 1, 3 * len(road) // 4))
        x, y, self.ground_z = map(float, road[index])
        ox, oy, oz = self.ue_offset
        self.ned_origin = (x - ox, y - oy, oz - self.ground_z)
        self.yaw = self.rng.uniform(0.0, 360.0)
        heading = math.radians(self.yaw)
        self.unit = np.array([math.cos(heading), math.sin(heading)])
        self.height = self.rng.uniform(2.7, 3.7)
        self.fall_time = self.rng.uniform(1.05, 1.25)
        self.speed = 2 * self.height / self.fall_time
        self._q = _compose_q(self._airsim, self.yaw)
        self.impact = None
        self.rest_pose = None
        self.previous_position = None
        self.teleport((0.0, 0.0, -self.height), self._q)
        self.parameters.update(actuator="scripted_fall_collision_sweep", ground_reference_ue=[x, y, self.ground_z],
                               start_height_m=self.height, expected_fall_time_s=self.fall_time,
                               manual_visual_review=True)

    def analytic_state(self, index):
        u = index * self.dt / self.fall_time
        z = min(0.45, self.height * (u * u - 1))
        return (0.0, 0.0, z), (0.0, 0.0, -self.speed * u), self.yaw

    def before_frame(self, index):
        if index == 0:
            self.collision_baseline = self.air.simGetCollisionInfo().time_stamp
        if self.rest_pose is None:
            pos, _, _ = self.analytic_state(index)
            self._apply_pose(self._airsim.Pose(self._airsim.Vector3r(*pos), self._q), ignore_collision=False)
        else:
            # Keep the simulator-reported impact pose visible for the remaining frames.
            self.air.simSetVehiclePose(self.rest_pose, True)
        self._last_idx = index

    def observe(self, snapshot):
        pose = self.air.simGetVehiclePose()
        p = pose.position
        ox, oy, oz = self.ue_offset
        center = np.array([ox + p.x_val, oy + p.y_val, oz - p.z_val])
        vel = np.zeros(3) if self.previous_position is None else (center - self.previous_position) / self.dt
        self.previous_position = center
        if self.impact is None:
            hit = self.air.simGetCollisionInfo()
            if hit.has_collided and hit.time_stamp > self.collision_baseline:
                hit_z = oz - float(hit.impact_point.z_val)
                if abs(hit_z - self.ground_z) > 0.8 or abs(hit.normal.z_val) < 0.55:
                    raise MotionFailure(f"Drone hit a non-ground surface: {hit.object_name}, z={hit_z:.2f}")
                self.impact = {"index": self._last_idx, "sim_frame": snapshot.frame,
                               "timestamp_ns": int(hit.time_stamp), "object_name": hit.object_name,
                               "point_ue": [ox + hit.impact_point.x_val, oy + hit.impact_point.y_val, hit_z],
                               "normal_ned": [hit.normal.x_val, hit.normal.y_val, hit.normal.z_val]}
                self.rest_pose = pose
        return ({"location": center.tolist(), "velocity": vel.tolist(), "yaw": self.yaw,
                 "ground_impact": self.impact}, self.synthetic_box(center))

    def motion_quality(self, timeline):
        if self.impact is None:
            raise MotionFailure("No fresh AirSim ground collision in the recorded frames")
        index = self.impact["index"]
        if not 8 <= index <= self.num_frames - 8:
            raise MotionFailure(f"Ground impact too close to a clip boundary: frame {index}")
        positions = np.array([frame["location"] for frame in timeline])
        drop = float(positions[0, 2] - positions[index, 2])
        rest_drift = float(np.linalg.norm(positions[index:] - positions[index], axis=1).max())
        if drop < 1.5 or rest_drift > 0.45:
            raise MotionFailure(f"Unclear fall or impact stop: drop={drop:.2f}, drift={rest_drift:.2f}")
        return {"impact": self.impact, "pre_impact_drop_m": drop, "post_impact_drift_m": rest_drift}


# Append new classes here. Replacing an existing class requires dataset migration.
ACTIONS = {
    s.name:s for s in (
        ActionSpec("walking",0,"walker","walking",Walking,(1.0,1.8),(3.5,5.0),(.4,1.1),55,revision="v4_compatible"),
        ActionSpec("driving",1,"vehicle","driving",Driving,(3.0,6.0),(8.5,11.5),(.9,2.2),40,revision="v4_compatible"),
        ActionSpec("running",2,"walker","walking",Running,(2.4,3.1),(3.8,5.2),(.4,1.1),55),
        ActionSpec("jumping",3,"walker","walking",Jumping,(0.0,0.0),(3.5,5.0),(.4,1.1),55,stationary=True),
        ActionSpec("turning_body",4,"walker","walking",TurningBody,(0.0,0.0),(3.5,5.0),(.4,1.1),55,stationary=True),
        ActionSpec("accelerating",5,"vehicle","driving",Accelerating,(4.7,6.0),(8.5,11.5),(.9,2.2),40),
        ActionSpec("decelerating",6,"vehicle","driving",Decelerating,(4.7,6.0),(8.5,11.5),(.9,2.2),40),
        ActionSpec("vehicle_rollover",7,"vehicle","driving",VehicleRollover,(1.0,2.3),(7.0,9.5),(1.1,2.0),40,revision="physics_rollover_v1",stationary=True),
        ActionSpec("waving",8,"walker","walking",Waving,(0.,0.),(3.5,4.6),(.3,.85),55,stationary=True),
        ActionSpec("arm_raising",9,"walker","walking",ArmRaising,(0.,0.),(3.5,4.6),(.3,.85),55,stationary=True),
        ActionSpec("squatting",10,"walker","walking",Squatting,(0.,0.),(3.2,4.5),(.3,.8),55,stationary=True),
        ActionSpec("bending",11,"walker","walking",Bending,(0.,0.),(3.2,4.5),(.3,.8),55,stationary=True),
        ActionSpec("turning_vehicle",12,"vehicle","driving",TurningVehicle,(2.6,3.5),(8.5,11.5),(.9,2.2),40),
        ActionSpec("door_operation",13,"vehicle","driving",DoorOperation,(0.,0.),(6.0,8.0),(.65,1.4),55,stationary=True),
        ActionSpec("relative_distance_change",14,"mixed","walking",RelativeDistanceChange,(.85,1.65),(5.,15.),(.45,2.),40),
        ActionSpec("drone_ascent",15,"air","driving",DroneAscent,(0.8,1.8),(3.2,3.7),(.5,1.5),40,revision="air_scene_v1"),
        ActionSpec("drone_accelerating",16,"air","driving",DroneAccelerating,(0.3,0.8),(2.5,3.5),(.5,1.5),40,revision="air_scene_v1"),
        ActionSpec("drone_barrel_roll",17,"air","driving",DroneBarrelRoll,(1.0,1.6),(2.2,3.2),(.5,1.5),40,revision="air_scene_v1"),
        ActionSpec("drone_descent",18,"air","driving",DroneDescent,(0.8,1.8),(3.2,3.7),(.5,1.5),40,revision="air_scene_v1"),
        ActionSpec("drone_yaw_spin",19,"air","driving",DroneYawSpin,(0.0,0.0),(2.0,3.0),(.5,1.5),40,revision="air_scene_v1",stationary=True),
        ActionSpec("drone_zigzag",20,"air","driving",DroneZigzag,(1.0,2.0),(3.2,3.8),(.5,1.5),40,revision="air_scene_v1"),
        ActionSpec("forward_jump",21,"walker","walking",ForwardJump,(1.0,1.5),(4.2,5.4),(.65,1.3),55),
        ActionSpec("vehicle_collision",22,"vehicle","driving",VehicleCollision,(2.4,3.2),(14.,17.),(1.2,2.4),25,revision="collision_sensor_v1"),
        ActionSpec("vehicle_pedestrian_collision",23,"vehicle","driving",VehiclePedestrianCollision,(2.4,3.2),(12.,15.),(1.2,2.3),25,revision="collision_sensor_v1"),
        ActionSpec("kicking",24,"walker","walking",Kicking,(0.,0.),(3.2,4.5),(.3,.8),55,stationary=True),
        ActionSpec("looking_around",25,"walker","walking",LookingAround,(0.,0.),(3.2,4.5),(.3,.8),55,stationary=True),
        ActionSpec("drone_ground_crash",26,"air","driving",DroneGroundCrash,(0.,0.),(4.2,5.1),(.4,1.2),30,revision="ground_collision_v1"),
        ActionSpec("rolling_cylinder",27,"prop","driving",RollingCylinder,(1.8,2.6),(4.5,6.0),(.8,1.6),30,revision="physics_roll_v1"),
        ActionSpec("vehicle_scatters_objects",28,"mixed","driving",VehicleScattersObjects,(3.8,4.6),(15.,19.),(2.0,3.0),25,revision="prop_collision_v1"),
        ActionSpec("vehicle_u_turn",29,"vehicle","driving",VehicleUTurn,(5.5,6.0),(8.5,11.5),(.9,2.2),40,revision="u_turn_v1_8"),
    )
}
if sorted(s.class_id for s in ACTIONS.values()) != list(range(len(ACTIONS))):
    raise RuntimeError("Action class IDs must be unique and contiguous starting at zero")
