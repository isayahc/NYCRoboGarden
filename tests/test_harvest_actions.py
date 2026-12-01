"""Feedback-backed simulated pickup, carried motion, release, Stop and shed home."""
import unittest

try:
    import mujoco
    import numpy as np
    from forma_core.control import MachineRegistry
    from simulation.garden_machine import GardenMachine
    from simulation.garden_patrol import CROP_BOTTOM_EXTENTS
except ImportError:
    GardenMachine = None


@unittest.skipIf(GardenMachine is None, 'Install garden simulation and Forma control dependencies')
class HarvestActionTests(unittest.TestCase):
    def setUp(self):
        self.adapter = GardenMachine()
        self.now = 0.
        self.machine = MachineRegistry().add_package(self.adapter.package(), self.adapter, clock=lambda: self.now)
        self.session = self.machine.claim('Test operator')['session_id']
        self.seq = 0
        self.command('arm')

    def command(self, op, **fields):
        self.seq += 1
        lease = self.machine.lease(self.session)
        return self.machine.command(dict(protocol_version=2, session_id=self.session,
            lease_id=lease['lease_id'], seq=self.seq, op=op, **fields))

    def ticks(self, count):
        for i in range(count):
            self.now += .02
            self.machine.tick()
            if i % 5 == 0:
                self.command('heartbeat')

    def action(self, name, expected='completed'):
        reply = self.command('action', action_id=name, parameters={})
        for _ in range(2000):
            self.ticks(1)
            evidence = self.machine.action_execution.snapshot(reply['run_id'])
            if evidence['status'] != 'running':
                self.assertEqual(evidence['status'], expected, evidence)
                return evidence
        self.fail(f'{name} never terminated')

    def test_all_three_vegetables_follow_tool_then_box_and_survive_home(self):
        for bed in (3, 2, 1):
            self.action(f'inspect_bed_{bed}')
            self.action(f'approach_bed_{bed}')
            picked = self.action(f'pick_bed_{bed}')
            self.assertTrue(picked['evidence']['observations'][f'carrying_bed_{bed}'])
            self.assertEqual(self.adapter.carried, bed-1)
            initial_z = self.adapter.data.mocap_pos[self.adapter.items[bed-1], 2]
            self.action(f'lift_bed_{bed}')
            self.assertGreater(self.adapter.data.mocap_pos[self.adapter.items[bed-1], 2], initial_z+.14)
            self.action('carry_to_box')
            np.testing.assert_allclose(self.adapter.data.mocap_pos[self.adapter.items[bed-1]],
                self.adapter.data.site_xpos[self.adapter.ik.tcp]+self.adapter.carry_offset, atol=1e-9)
            deposited = self.action(f'deposit_bed_{bed}')
            self.assertTrue(deposited['evidence']['observations'][f'boxed_bed_{bed}'])
            self.assertIsNone(self.adapter.carried)
        self.assertEqual(self.adapter.observations()['box_count'], 3)
        self.action('return_home')
        obs = self.adapter.observations()
        self.assertTrue(obs['at_home'])
        self.assertEqual(obs['home']['charging'], 'mock-connected')
        self.assertFalse(obs['home']['physical_charging'])
        self.assertEqual(obs['box_count'], 3)
        self.assertTrue(all(b['pickable_remaining'] == 0 for b in obs['beds']))
        for bed in range(3):
            local = self.adapter.data.xmat[self.adapter.box].reshape(3, 3).T @ (
                self.adapter.data.mocap_pos[self.adapter.items[bed]]-self.adapter.data.xpos[self.adapter.box])
            np.testing.assert_allclose(local, [-.14+bed*.14, 0, .012+CROP_BOTTOM_EXTENTS[bed]], atol=1e-9)
        for bed in (1, 2, 3):
            for step in ('dock_to_unload', 'above_basket', 'retrieve', 'lift_from_basket',
                         'above_storage', 'lower_to_storage', 'release_storage', 'clear_storage'):
                self.action(f'{step}_{bed}')
            self.assertTrue(self.adapter.observations()[f'stored_bed_{bed}'])
        self.action('return_home')
        self.assertEqual(self.adapter.observations()['box_count'], 0)
        self.assertEqual(self.adapter.observations()['stored_count'], 3)
        np.testing.assert_allclose(self.adapter.data.mocap_pos[self.adapter.items], self.adapter.storage)
        self.action('inspect_bed_1')
        # Stored crops remain at the shed when the robot drives away.
        np.testing.assert_allclose(self.adapter.data.mocap_pos[self.adapter.items], self.adapter.storage)
        self.machine.release(self.session)
        before = self.adapter.data.mocap_pos.copy()
        for _ in range(100):
            self.now += .02
            self.machine.tick()
        np.testing.assert_array_equal(before, self.adapter.data.mocap_pos)

    def test_stop_while_carrying_freezes_everything_then_can_resume_deposit(self):
        self.action('inspect_bed_3')
        self.action('approach_bed_3')
        self.action('pick_bed_3')
        self.command('action', action_id='lift_bed_3', parameters={})
        self.ticks(15)
        self.machine.release(self.session)
        joints, items = self.adapter.data.qpos.copy(), self.adapter.data.mocap_pos.copy()
        for _ in range(100):
            self.now += .02
            self.machine.tick()
        np.testing.assert_array_equal(joints, self.adapter.data.qpos)
        np.testing.assert_array_equal(items, self.adapter.data.mocap_pos)
        self.assertEqual(self.adapter.carried, 2)
        self.session = self.machine.claim('Next task')['session_id']
        self.command('arm')
        np.testing.assert_array_equal(items, self.adapter.data.mocap_pos)
        self.action('lift_bed_3')
        self.action('carry_to_box')
        self.action('deposit_bed_3')
        self.assertEqual(self.adapter.observations()['box_count'], 1)
        # A harvested vegetable cannot silently respawn or count as another pick.
        self.action('pick_bed_3', expected='timed_out')
        self.assertEqual(self.adapter.observations()['box_count'], 1)
        self.assertIsNone(self.adapter.carried)

    def test_opening_away_from_box_does_not_claim_harvest(self):
        self.action('inspect_bed_2')
        self.action('approach_bed_2')
        self.action('pick_bed_2')
        self.action('lift_bed_2')
        self.action('deposit_bed_2', expected='timed_out')
        self.assertEqual(self.adapter.produce[1], 'dropped')
        self.assertEqual(self.adapter.observations()['box_count'], 0)
        self.assertFalse(self.adapter.observations()['boxed_bed_2'])

    def test_shed_and_port_are_in_shared_model_and_idle_is_stationary(self):
        self.assertGreaterEqual(self.adapter.model.geom('shed_roof').id, 0)
        self.assertGreaterEqual(self.adapter.model.geom('mock_charge_port').id, 0)
        self.assertEqual(self.adapter.observations()['base_mm'], [2350., 1300.])
        before = self.adapter.data.qpos.copy()
        self.ticks(100)
        np.testing.assert_array_equal(before, self.adapter.data.qpos)

    def test_sampled_arm_path_clears_shallow_bed(self):
        model = self.adapter.model
        scratch = mujoco.MjData(model)
        arm_geoms = []
        for geom in range(model.ngeom):
            body = int(model.geom_bodyid[geom])
            while body:
                if body == model.body('arm_base').id:
                    arm_geoms.append(geom)
                    break
                body = int(model.body_parentid[body])
        minimum, closest = 1., None
        local_points = {}
        for geom in arm_geoms:
            if model.geom_type[geom] == mujoco.mjtGeom.mjGEOM_MESH:
                mesh = int(model.geom_dataid[geom])
                start, count = int(model.mesh_vertadr[mesh]), int(model.mesh_vertnum[mesh])
                local_points[geom] = model.mesh_vert[start:start+count]
            else:
                local_points[geom] = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * model.geom_size[geom]
        for bed in range(3):
            self.action(f'inspect_bed_{bed+1}')
            scratch.qpos[:] = self.adapter.data.qpos
            above = np.radians(list(self.adapter.lift_poses[bed].values()))
            pick = np.radians(list(self.adapter.pick_poses[bed].values()))
            basket = np.radians(list(self.adapter.box_pose.values()))
            segments = [(np.zeros(5), above, .028, .028), (above, pick, .028, .012),
                        (pick, above, .012, .012), (above, basket, .012, .012),
                        (basket, above, .028, .028)]
            for segment, (start, end, grip_start, grip_end) in enumerate(segments):
                for fraction in np.linspace(0, 1, 81):
                    scratch.qpos[self.adapter.ik.qids] = start+(end-start)*fraction
                    opening = grip_start+(grip_end-grip_start)*fraction
                    for side in ('left', 'right'):
                        scratch.qpos[model.joint(f'arm_finger_{side}').qposadr[0]] = opening
                    mujoco.mj_forward(model, scratch)
                    bounds = {}
                    for geom in arm_geoms:
                        points = local_points[geom] @ scratch.geom_xmat[geom].reshape(3, 3).T + scratch.geom_xpos[geom]
                        bounds[geom] = points.min(axis=0), points.max(axis=0)
                    for obstacle in (model.geom(f'bed_{bed}').id, model.geom(f'bed_soil_{bed}').id):
                        for geom in arm_geoms:
                            low, high = bounds[geom]
                            center, size = scratch.geom_xpos[obstacle], model.geom_size[obstacle]
                            # World-space AABB gap is a conservative lower bound,
                            # independent of MuJoCo 3.3 box-distance degeneracies.
                            distance = np.linalg.norm(np.maximum(0., np.maximum(center-size-high, low-center-size)))
                            if distance < minimum:
                                minimum = distance
                                closest = (bed, model.body(int(model.geom_bodyid[geom])).name, model.geom(obstacle).name, segment, fraction, scratch.site_xpos[self.adapter.ik.tcp].tolist())
            self.assertEqual(model.geom(f'bed_{bed}').size[1], .10)
        self.assertGreater(minimum, .005, f'Sampled arm-to-bed clearance: {minimum*1000:.2f} mm; {closest}')


if __name__ == '__main__':
    unittest.main()
