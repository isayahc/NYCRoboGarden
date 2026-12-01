"""Command-driven Forma adapter for the existing garden's kinematic MuJoCo world.

Each mounted ASTRA/SO-101 assembly binds its own joints in the shared garden.
No mission clock or autonomous idle motion is used here. Produce attachment is
an explicit kinematic gripper simulation, not contact physics.
"""
from __future__ import annotations

import hashlib
import math

import mujoco
import numpy as np

from forma_core.control.models import AxisDefinition, MachineDefinition, AxisFeedback, AdapterDiagnostics, Feedback
from forma_core.control.package import AdapterContract, ObservationSpec, MachineAction, MachinePackage, ActionParameter, CompletionRule, ObservationCondition
from simulation.garden_patrol import (BEDS, CROPS, leg_pose, ACCESSIBLE_BED_Y,
                                      ACCESSIBLE_PLANT_Y, ACCESSIBLE_SOIL_Z, ACCESSIBLE_PLANT_OFFSETS,
                                      CROP_BOTTOM_EXTENTS)
from simulation.garden_home import HOME_MM, FLEET_HOMES_MM, UNLOAD_Y_MM
from simulation.arm_kinematics import ArmKinematics
from simulation.garden_world import GardenWorld


class GardenMachine:
    mode = 'virtual'
    machine_id = 'garden-rover'
    home_mm = HOME_MM
    aisle_y_mm = 960.

    def __init__(self, world=None, index=0):
        self.world = world if world is not None else GardenWorld(robots=1)
        self.prefix = '' if index == 0 else 'rover2_'
        self.machine_id = 'garden-rover' if index == 0 else 'garden-rover-2'
        self.home_mm = FLEET_HOMES_MM[index] if self.world.robot_count == 2 else HOME_MM
        self.model, self.data = self.world.model, self.world.data
        self.root = int(self.model.joint(self.prefix+'root').qposadr[0])
        self.ik = ArmKinematics(self.model, self.prefix)
        self.items, self.sources = self.world.items, self.world.sources
        self.storage, self.produce = self.world.storage, self.world.produce
        self.carried = None
        self.carry_offset = np.zeros(3)
        self.dropped = self.world.dropped
        self.box = self.model.body(self.prefix+'collection_box').id
        self.box_drop = self.model.site(self.prefix+'box_drop').id
        self.mount = self.model.body(self.prefix+'arm_mount').id
        self.fingers = [int(self.model.joint(self.prefix+f'arm_finger_{side}').qposadr[0]) for side in ('left', 'right')]
        self.enabled = False
        self.gait_time = 0.
        self.arm = {f'arm_{i}': self.model.joint(self.prefix+f'arm_{i}') for i in range(1, 6)}
        axes = [
            AxisDefinition(axis_id='base_x', label='Aisle X / shed', unit='mm', minimum=-1500., maximum=2800., neutral=self.home_mm[0], max_rate=350.),
            AxisDefinition(axis_id='base_y', label='Aisle Y', unit='mm', minimum=950., maximum=3200. if self.world.robot_count == 2 else 1600., neutral=self.home_mm[1], max_rate=350.),
        ]
        axes += [AxisDefinition(axis_id=name, label=f'SO-101 joint {i}', unit='degree',
            minimum=math.degrees(float(joint.range[0])), maximum=math.degrees(float(joint.range[1])),
            neutral=math.degrees(float(np.clip(0., *joint.range))), max_rate=30.)
            for i, (name, joint) in enumerate(self.arm.items(), 1)]
        axes.append(AxisDefinition(axis_id='gripper', label='Simulated gripper opening', unit='mm',
                                   minimum=0., maximum=35., neutral=28., max_rate=20.))
        self.definition = MachineDefinition(machine_id=self.machine_id, name=f'Rover {index+1} · {"Amber" if index == 0 else "Blue"} ASTRA + SO-101',
            description='Task-driven kinematic garden rover. Stands by until assigned a goal.', axes=axes)
        self.positions = {a.axis_id: a.neutral for a in axes}
        self.world.adapters[self.machine_id] = self
        self._pose(False)
        # Solve in scratch data: planning never moves the live world.
        scratch = mujoco.MjData(self.model)
        self.pick_poses, self.lift_poses = {}, {}
        for bed, source in enumerate(self.sources):
            scratch.qpos[:] = self.data.qpos
            leg_pose(self.model, scratch, 0., self.prefix)
            scratch.qpos[self.root:self.root+7] = (BEDS[bed], self.aisle_y_mm/1000, -.026, 0, 0, 0, 1)
            # Approach above the exposed harvest edge, descend, then retrace the
            # same IK branch through the central opening between plants.
            q = self.ik.solve(scratch, source + [0, 0, .18], np.zeros(5))
            self.lift_poses[bed] = dict(zip(self.arm, np.degrees(q).tolist()))
            q = self.ik.solve(scratch, source, q)
            self.pick_poses[bed] = dict(zip(self.arm, np.degrees(q).tolist()))
        target = scratch.site_xpos[self.box_drop].copy() - [0, 0, .05]
        q = self.ik.solve(scratch, target, q)
        self.box_pose = dict(zip(self.arm, np.degrees(q).tolist()))
        self.retrieve_poses, self.basket_lift_poses = {}, {}
        self.storage_approach_poses, self.storage_poses = {}, {}
        for bed, target in enumerate(self.storage):
            scratch.qpos[:] = self.data.qpos
            leg_pose(self.model, scratch, 0., self.prefix)
            scratch.qpos[self.root:self.root+7] = (target[0], UNLOAD_Y_MM/1000, -.026, 0, 0, 0, 1)
            mujoco.mj_forward(self.model, scratch)
            slot = self._box_slot(bed, scratch)
            q = self.ik.solve(scratch, slot + [0, 0, .14], np.zeros(5))
            self.basket_lift_poses[bed] = dict(zip(self.arm, np.degrees(q).tolist()))
            lowered = self.ik.solve(scratch, slot, q)
            self.retrieve_poses[bed] = dict(zip(self.arm, np.degrees(lowered).tolist()))
            q = self.ik.solve(scratch, target + [0, 0, .18], q)
            self.storage_approach_poses[bed] = dict(zip(self.arm, np.degrees(q).tolist()))
            q = self.ik.solve(scratch, target, q)
            self.storage_poses[bed] = dict(zip(self.arm, np.degrees(q).tolist()))
        # Hash compiled model content rather than local paths.
        digest = hashlib.sha256()
        for value in (self.model.names, self.model.body_pos, self.model.body_quat, self.model.jnt_range,
                      self.model.geom_pos, self.model.geom_size, self.model.mesh_vert, self.model.mesh_face):
            digest.update(value if isinstance(value, bytes) else value.tobytes())
        self.configuration_hash = digest.hexdigest()

    def _pose(self, moving):
        leg_pose(self.model, self.data, self.gait_time if moving else 0., self.prefix)
        self.data.qpos[self.root:self.root+7] = (self.positions['base_x']/1000, self.positions['base_y']/1000, -.026, 0, 0, 0, 1)
        for name, joint in self.arm.items():
            self.data.qpos[joint.qposadr[0]] = math.radians(self.positions[name])
        for qid in self.fingers:
            self.data.qpos[qid] = self.positions['gripper']/1000
        mujoco.mj_forward(self.model, self.data)
        self._sync_produce()

    def _sync_produce(self):
        tcp = self.data.site_xpos[self.ik.tcp].copy()
        grip = float(self.data.qpos[self.fingers[0]])
        box_drop = self.data.site_xpos[self.box_drop]
        if self.carried is not None and grip >= .024:
            bed = self.carried
            if np.linalg.norm(tcp - self.storage[bed]) < .012:
                self.produce[bed] = 'stored'
            elif np.linalg.norm(tcp - box_drop) < .085:
                self.produce[bed] = 'boxed'
            else:
                self.produce[bed] = 'dropped'
                self.dropped[bed] = tcp + self.carry_offset
            self.carried = None
        if self.carried is None and grip <= .014:
            for bed, source in enumerate(self.sources):
                if self.world.crop_reservations[bed] not in (None, self.machine_id):
                    continue
                if self.produce[bed] == 'boxed' and (self.world.owners[bed] != self.machine_id or np.linalg.norm(self.data.qpos[self.root:self.root+2] - [self.storage[bed, 0], UNLOAD_Y_MM/1000]) >= .005):
                    continue  # Basket retrieval is only enabled at that crop's unload dock.
                candidate = self._box_slot(bed) if self.produce[bed] == 'boxed' else source
                if self.produce[bed] in ('available', 'boxed') and np.linalg.norm(tcp-candidate) < .008:
                    self.carried = bed
                    self.carry_offset = candidate-tcp
                    self.produce[bed] = 'carried'
                    self.world.owners[bed] = self.machine_id
                    break
        self.world.sync_produce()

    def _box_slot(self, bed, data=None):
        data = self.data if data is None else data
        return data.xpos[self.box] + data.xmat[self.box].reshape(3, 3) @ np.array([-.14 + bed*.14, 0, .012+CROP_BOTTOM_EXTENTS[bed]])

    def apply(self, commands, enabled):
        self.enabled = enabled
        if not enabled:
            return  # Preserve the final pose, including at Stop or task completion.
        previous = dict(self.positions)
        self.positions.update({k: v for k, v in commands.items() if v is not None})
        if previous == self.positions:
            return  # Heartbeats/re-arming must not reset the frozen leg pose.
        distance = math.hypot(self.positions['base_x']-previous['base_x'], self.positions['base_y']-previous['base_y'])
        self.gait_time += distance / 250.
        self._pose(distance > .001)

    def observations(self):
        xy = self.data.qpos[self.root:self.root+2] * 1000
        result = dict(provenance='simulated-ground-truth', simulation='kinematic-mujoco',
            base_mm=xy.tolist(), tcp_mm=(self.data.site_xpos[self.ik.tcp]*1000).tolist(),
            at_home=bool(np.linalg.norm(xy-self.home_mm) < 5),
            home=dict(name='Charging shed', waypoint_mm=list(self.home_mm), charging='mock-connected' if np.linalg.norm(xy-self.home_mm) < 5 else 'away', physical_charging=False),
            attachment='simulated proximity attachment; no contact physics',
            carried_bed=self.carried+1 if self.carried is not None else None,
            box_count=sum(status == 'boxed' and self.world.owners[i] == self.machine_id for i, status in enumerate(self.produce)),
            stored_count=self.produce.count('stored'),
            storage_bins=[dict(bed=i+1, crop=CROPS[i], position_mm=(point*1000).tolist(),
                               docking_waypoint_mm=[point[0]*1000, UNLOAD_Y_MM], occupied=self.produce[i] == 'stored')
                          for i, point in enumerate(self.storage)],
            produce=[dict(bed=i+1, crop=CROPS[i], status=status, owner=self.world.owners[i], reserved_by=self.world.crop_reservations[i], position_mm=(self.data.mocap_pos[self.items[i]]*1000).tolist()) for i, status in enumerate(self.produce)],
            peers=[dict(machine_id=key, base_mm=(other.data.qpos[other.root:other.root+2]*1000).tolist(), home_mm=list(other.home_mm)) for key, other in self.world.adapters.items() if key != self.machine_id],
            waiting_for=self.world.waiting.get(self.machine_id),
            beds=[dict(bed=i+1, crop=crop, center_mm=[x*1000, ACCESSIBLE_BED_Y*1000, ACCESSIBLE_SOIL_Z*1000],
                       harvest_edge_mm=(self.sources[i]*1000).tolist(),
                       inspection_waypoint_mm=[x*1000, self.aisle_y_mm],
                       pickable_remaining=int(self.produce[i] == 'available'), harvest_status=self.produce[i], reserved_by=self.world.crop_reservations[i],
                       plant_count=len(ACCESSIBLE_PLANT_OFFSETS),
                       plant_positions_mm=[[(x+dx)*1000, ACCESSIBLE_PLANT_Y*1000, ACCESSIBLE_SOIL_Z*1000]
                                           for dx in ACCESSIBLE_PLANT_OFFSETS],
                       plant_access_waypoints_mm=[[(x+dx)*1000, self.aisle_y_mm] for dx in ACCESSIBLE_PLANT_OFFSETS],
                       source='fictional scene definition')
                  for i, (x, crop) in enumerate(zip(BEDS, CROPS))])
        result.update({f'at_bed_{i+1}': bool(np.linalg.norm(xy-[x*1000, self.aisle_y_mm]) < 5)
                       for i, x in enumerate(BEDS)})
        for bed in range(3):
            result[f'carrying_bed_{bed+1}'] = self.carried == bed
            result[f'boxed_bed_{bed+1}'] = self.produce[bed] == 'boxed' and self.world.owners[bed] == self.machine_id
            result[f'lifted_bed_{bed+1}'] = bool(self.carried == bed and self.data.mocap_pos[self.items[bed], 2] > .46)
            result[f'stored_bed_{bed+1}'] = self.produce[bed] == 'stored'
            result[f'at_unload_bed_{bed+1}'] = bool(np.linalg.norm(xy-[self.storage[bed, 0]*1000, UNLOAD_Y_MM]) < 5)
            result[f'above_bed_{bed+1}'] = bool(np.linalg.norm(self.data.site_xpos[self.ik.tcp] - (self.sources[bed]+[0, 0, .18])) < .005)
        return result

    def read(self):
        actual = {'base_x': float(self.data.qpos[self.root]*1000), 'base_y': float(self.data.qpos[self.root+1]*1000)}
        actual.update({name: math.degrees(float(self.data.qpos[joint.qposadr[0]])) for name, joint in self.arm.items()})
        actual['gripper'] = float(self.data.qpos[self.fingers[0]]*1000)
        return Feedback(mode='virtual', axes={k: AxisFeedback(simulated=v) for k, v in actual.items()},
            diagnostics=AdapterDiagnostics(kind='garden-kinematics', status='ready', output_enabled=self.enabled,
                                           details=self.observations()))

    def describe(self):
        observations = {name: ObservationSpec(path=[name], value_type='boolean')
                        for name in ['at_home', *[f'{prefix}_bed_{i+1}' for prefix in ('at', 'carrying', 'boxed', 'lifted', 'stored', 'at_unload', 'above') for i in range(len(BEDS))]]}
        return AdapterContract(adapter_id='nyc-robo-garden.mujoco-kinematics', mode='virtual', evidence='ideal-kinematics',
            configuration_sha256=self.configuration_hash,
            actuators={a.axis_id: f'mujoco/qpos/{a.axis_id}' for a in self.definition.axes}, handlers=['move'], observations=observations)

    def package(self):
        base = ['base_x', 'base_y']
        rates = {a.axis_id: a.max_rate for a in self.definition.axes}
        actions = [MachineAction(action_id='navigate', label='Move within the north aisle (mm)', handler='move',
            parameters={a.axis_id: ActionParameter(unit=a.unit, minimum=a.minimum, maximum=a.maximum)
                        for a in self.definition.axes if a.axis_id in base},
            parameter_axes={a: a for a in base}, axes=base, rates={a: rates[a] for a in base},
            completion=CompletionRule(source='simulated', tolerance=2.))]
        for i, (x, crop) in enumerate(zip(BEDS, CROPS), 1):
            actions.append(MachineAction(action_id=f'inspect_bed_{i}', label=f'Visit and inspect bed {i}: {crop}', handler='move',
                targets={'base_x': x*1000, 'base_y': self.aisle_y_mm}, axes=base, rates={a: rates[a] for a in base},
                completion=CompletionRule(source='simulated', tolerance=2., dwell_s=.5,
                    conditions=[ObservationCondition(observation=f'at_bed_{i}', operator='eq', value=True)])))
            for verb, targets, condition in (
                ('approach', {**self.lift_poses[i-1], 'gripper': 28.}, f'above_bed_{i}'),
                ('pick', {'base_x': x*1000, 'base_y': self.aisle_y_mm, **self.pick_poses[i-1], 'gripper': 12.}, f'carrying_bed_{i}'),
                ('lift', {**self.lift_poses[i-1], 'gripper': 12.}, f'lifted_bed_{i}'),
                ('deposit', {'gripper': 28.}, f'boxed_bed_{i}'),
            ):
                # Deposit is release-only at the box pose. First use carry_to_box.
                actions.append(MachineAction(action_id=f'{verb}_bed_{i}', label=f'{verb.title()} {crop} (simulated)', handler='move',
                    targets=targets, axes=list(targets), rates={a: rates[a] for a in targets},
                    completion=CompletionRule(source='simulated', tolerance=.5, dwell_s=.2,
                        conditions=[ObservationCondition(observation=condition, operator='eq', value=True)])))
            dock = {'base_x': self.storage[i-1, 0]*1000, 'base_y': UNLOAD_Y_MM,
                    **{a: 0. for a in self.arm}, 'gripper': 28.}
            unload_steps = (
                ('dock_to_unload', dock, f'at_unload_bed_{i}'),
                ('above_basket', {**self.basket_lift_poses[i-1], 'gripper': 28.}, None),
                ('retrieve', {**self.retrieve_poses[i-1], 'gripper': 12.}, f'carrying_bed_{i}'),
                ('lift_from_basket', {**self.basket_lift_poses[i-1], 'gripper': 12.}, f'lifted_bed_{i}'),
                ('above_storage', {**self.storage_approach_poses[i-1], 'gripper': 12.}, None),
                ('lower_to_storage', {**self.storage_poses[i-1], 'gripper': 12.}, f'carrying_bed_{i}'),
                ('release_storage', {'gripper': 28.}, f'stored_bed_{i}'),
                ('clear_storage', {**self.storage_approach_poses[i-1], 'gripper': 28.}, f'stored_bed_{i}'),
            )
            for verb, targets, condition in unload_steps:
                actions.append(MachineAction(action_id=f'{verb}_{i}', label=f'{verb.replace("_", " ").title()}: {crop}', handler='move',
                    targets=targets, axes=list(targets), rates={a: rates[a] for a in targets},
                    completion=CompletionRule(source='simulated', tolerance=.5, dwell_s=.15,
                        conditions=[ObservationCondition(observation=condition, operator='eq', value=True)] if condition else [])))
        box_targets = {**self.box_pose, 'gripper': 12.}
        actions.append(MachineAction(action_id='carry_to_box', label='Carry held vegetable above collection box', handler='move',
            targets=box_targets, axes=list(box_targets), rates={a: rates[a] for a in box_targets},
            completion=CompletionRule(source='simulated', tolerance=.5)))
        actions.append(MachineAction(action_id='return_home', label='Park in charging shed and stow arm (mock dock)', handler='move',
            targets={a.axis_id: a.neutral for a in self.definition.axes}, axes=list(rates), rates=rates,
            completion=CompletionRule(source='simulated', tolerance=2.,
                conditions=[ObservationCondition(observation='at_home', operator='eq', value=True)])))
        actions.append(MachineAction(action_id='move_arm', label='Move SO-101 arm joints (degrees)', handler='move',
            parameters={a.axis_id: ActionParameter(unit=a.unit, minimum=a.minimum, maximum=a.maximum)
                        for a in self.definition.axes if a.axis_id in self.arm},
            parameter_axes={a: a for a in self.arm}, axes=list(self.arm), rates={a: rates[a] for a in self.arm},
            completion=CompletionRule(source='simulated', tolerance=.5)))
        return MachinePackage(definition=self.definition, model_source='external', adapter=self.describe(), actions=actions,
            operating_notes=[
                'This is one ASTRA rover with a rigidly mounted SO-101 arm, operating in a shared garden scene. Base positions are millimeters; arm joints are degrees.',
                'Use inspect_bed_N to visit a crop bed and verify arrival before reporting its simulated scene observations. Bed numbers and crops are in the observations.',
                'Inspection reads known scene metadata and pose feedback. There is no camera, crop-health sensor, ripeness inference, or physical measurement.',
                'Navigation is bounded kinematic interpolation in the north aisle; no dynamic locomotion, balance, obstacle avoidance, or contact validation is provided.',
                'There is one pickable vegetable per bed, in addition to eight decorative plants. Status available means at the bed, boxed means in the rover transport basket, stored means delivered to a fixed shed bin. Nothing automatically respawns.',
                'Harvest bed N in this order: inspect_bed_N, approach_bed_N (open fingers above accessible edge), pick_bed_N (descend), lift_bed_N, carry_to_box, deposit_bed_N. Verify carrying/lifted/boxed observations. Do not skip the approach. Harvest actions use simulated proximity attachment, not contact physics.',
                'IMPORTANT: deposit_bed_N opens the fingers. Always finish carry_to_box first; opening away from the box drops the crop and cannot count as a harvest. Finish depositing any held crop before return_home, which opens the gripper.',
                'The rover basket is temporary transport. By default, harvesting includes delivering all boxed vegetables to the crop-specific storage bins at the shed, unless the user explicitly asks to keep them aboard. Stored vegetables stay at the shed when the rover leaves.',
                'To unload boxed crop N use this exact sequence: dock_to_unload_N, above_basket_N, retrieve_N, lift_from_basket_N, above_storage_N, lower_to_storage_N, release_storage_N, clear_storage_N. These actions align to its bin, lift it from its basket slot, then lower and release it in the stationary bin. Verify stored_bed_N before claiming delivery. Do not retrieve a stored or unavailable crop.',
                f'Your home is the shed dock at {list(self.home_mm)} mm. Use return_home for YOUR dock. Docking is simulated; no electricity or real battery is modeled.',
                'Two rovers can share this world. Check produce owner and reserved_by: only pick unreserved available crops or those reserved by you; only unload crops in YOUR basket. Never claim or retrieve another rover\'s crop. Stored counts are shared. Choose a different available crop when one is reserved.',
                'The host reserves base-motion corridors and unloading space. It may wait for another rover to clear a route while maintaining your heartbeat. This is coarse base separation, not general collision-aware robot physics.',
                'Watering and seed handling remain unsupported. Do not claim them completed.',
                'Finish the assigned goal and release control. Only return_home when requested; otherwise remain at the last position. There is no automatic patrol or queued repeat.',
            ])
