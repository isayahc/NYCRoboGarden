"""Single authoritative model/data and crop inventory for the garden fleet."""
import mujoco
import numpy as np

from simulation.garden_patrol import build_model, leg_pose, BEDS, CROP_BOTTOM_EXTENTS
from simulation.garden_home import HOME_MM, FLEET_HOMES_MM, STORAGE_POINTS


class GardenWorld:
    def __init__(self, robots=2):
        self.robot_count = robots
        self.model = build_model(harvest=True, shed=True, robots=robots)
        self.data = mujoco.MjData(self.model)
        self.adapters = {}
        self.items = [int(self.model.body(f'harvest_item_{b}').mocapid[0]) for b in range(len(BEDS))]
        self.sources = [self.data.mocap_pos[item].copy() for item in self.items]
        self.storage = np.array(STORAGE_POINTS)
        for bed, extent in enumerate(CROP_BOTTOM_EXTENTS):
            floor = self.model.geom(f'storage_bin_{bed}_floor')
            self.storage[bed, 2] = float(floor.pos[2] + floor.size[2]) + extent
        self.produce = ['available'] * len(BEDS)
        self.owners = [None] * len(BEDS)
        self.crop_reservations = [None] * len(BEDS)
        self.dropped = {}
        self.routes = {}
        self.waiting = {}
        for index in range(robots):
            prefix = '' if index == 0 else 'rover2_'
            root = int(self.model.joint(prefix+'root').qposadr[0])
            home = FLEET_HOMES_MM[index] if robots == 2 else HOME_MM
            self.data.qpos[root:root+7] = (home[0]/1000, home[1]/1000, -.026, 0, 0, 0, 1)
            leg_pose(self.model, self.data, 0., prefix)
        mujoco.mj_forward(self.model, self.data)

    def sync_produce(self):
        for bed, item in enumerate(self.items):
            state = self.produce[bed]
            owner = self.adapters.get(self.owners[bed])
            position = self.sources[bed]
            if state == 'carried' and owner:
                position = self.data.site_xpos[owner.ik.tcp] + owner.carry_offset
            elif state == 'boxed' and owner:
                position = owner._box_slot(bed)
            elif state == 'stored':
                position = self.storage[bed]
            elif state == 'dropped':
                position = self.dropped[bed]
            self.data.mocap_pos[item] = position
        mujoco.mj_forward(self.model, self.data)

    def release(self, machine_id):
        self.routes.pop(machine_id, None)
        self.waiting.pop(machine_id, None)
        for bed, owner in enumerate(self.crop_reservations):
            if owner == machine_id:
                self.crop_reservations[bed] = None
