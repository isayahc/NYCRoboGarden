"""Integration checks for the mounted mobile-manipulator visual demonstration."""
import math
import unittest

try:
    import mujoco
    import numpy as np
    from simulation.garden_patrol import BEDS, PERIOD, build_model, pose, route
    from simulation.garden_patrol import ACCESSIBLE_PLANT_OFFSETS, leg_pose
    from simulation.arm_kinematics import ArmKinematics
except ImportError:
    mujoco = None


@unittest.skipIf(mujoco is None, 'Install requirements-simulation.txt for model checks')
class PatrolTests(unittest.TestCase):
    """Check model assembly, attachment, route closure and obstacle separation."""

    def test_both_arms_reach_every_plant_from_the_aisle(self):
        model = build_model(harvest=True, shed=True, robots=2)
        data = mujoco.MjData(model)
        # Actual crop features: both tomato fruit centers, lettuce crown and
        # carrot shoulder. Approach from above before descending to each target.
        crop_targets = (((.045, .025, .12), (-.045, .025, .23)),
                        ((0, 0, .07),), ((0, 0, .005),))
        for prefix in ('', 'rover2_'):
            ik = ArmKinematics(model, prefix)
            root = int(model.joint(prefix+'root').qposadr[0])
            for bed in range(3):
                for plant in range(len(ACCESSIBLE_PLANT_OFFSETS)):
                    for offset in crop_targets[bed]:
                        with self.subTest(rover=prefix, bed=bed, plant=plant, offset=offset):
                            mujoco.mj_resetData(model, data)
                            mujoco.mj_forward(model, data)
                            target = data.xpos[model.body(f'crop_{bed}_{plant}').id] + offset
                            self.assertTrue(-1.5 <= target[0] <= 2.8)
                            leg_pose(model, data, 0, prefix)
                            data.qpos[root:root+7] = (target[0], .96, -.026, 0, 0, 0, 1)
                            q = ik.solve(data, target + [0, 0, .18], np.zeros(5))
                            q = ik.solve(data, target, q)
                            self.assertLess(np.linalg.norm(data.site_xpos[ik.tcp]-target), .003)
                            self.assertTrue(np.all(q >= ik.limits[:, 0]))
                            self.assertTrue(np.all(q <= ik.limits[:, 1]))

    def test_harvestable_crops_are_planted_at_full_scale(self):
        model = build_model(harvest=True, shed=True, robots=2)
        data = mujoco.MjData(model)
        mujoco.mj_forward(model, data)
        for bed in range(3):
            self.assertEqual(mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, f'harvest_edge_{bed}'), -1)
            self.assertGreaterEqual(int(model.body(f'harvest_item_{bed}').mocapid[0]), 0)
        planted = model.body('crop_1_0')
        pickable = model.body('harvest_item_1')
        # Leaf/crown geometry uses the same scale, not a miniature copy.
        for offset in range(7):
            np.testing.assert_allclose(model.geom_size[int(planted.geomadr[0])+offset],
                                       model.geom_size[int(pickable.geomadr[0])+offset])
        carrot = model.body('harvest_item_2')
        root = int(carrot.geomadr[0])
        soil = .25
        self.assertLess(data.geom_xpos[root, 2]-model.geom_size[root, 2], soil)
        self.assertGreater(data.geom_xpos[root, 2]+model.geom_size[root, 2], soil)
        tomato = model.body('harvest_item_0').id
        plant = model.body('harvest_tomato_plant').id
        np.testing.assert_allclose(data.xpos[tomato]-data.xpos[plant], [.045, .025, .12], atol=1e-9)

    def test_full_loop(self) -> None:
        """Sample one patrol, verifying attachment and actual geom bounds versus beds."""
        model = build_model()
        data = mujoco.MjData(model)
        chassis = model.body('frontbase').id
        mount = model.body('arm_mount').id
        robot_bodies = {chassis}
        for body in range(chassis + 1, model.nbody):
            if model.body_parentid[body] in robot_bodies:
                robot_bodies.add(body)
        robot_geoms = [g for g in range(model.ngeom) if model.geom_bodyid[g] in robot_bodies]
        for t in np.linspace(0, PERIOD, 181):
            pose(model, data, float(t))
            self.assertTrue(np.isfinite(data.qpos).all())
            local_mount = data.xmat[chassis].reshape(3, 3).T @ (data.xpos[mount]-data.xpos[chassis])
            np.testing.assert_allclose(local_mount, (0, .10, .39), atol=1e-9)
            for g in robot_geoms:
                # MuJoCo's geom bounding sphere encloses every rendered mesh vertex.
                x, y = data.geom_xpos[g, :2]
                radius = model.geom_rbound[g]
                for bed_x in BEDS:
                    distance = math.hypot(max(abs(x-bed_x)-.32, 0), max(abs(y)-.65, 0))
                    self.assertGreater(distance, radius, f'bed clearance at t={t}, geom={g}')
        np.testing.assert_allclose(route(0), route(PERIOD), atol=1e-12)
        end_pose = data.qpos.copy()
        pose(model, data, 0)
        np.testing.assert_allclose(data.qpos, end_pose, atol=1e-10)
        for name in ('1', '2', '3', '4', '5'):
            joint = model.joint('arm_'+name)
            value = data.qpos[joint.qposadr[0]]
            self.assertGreaterEqual(value, joint.range[0])
            self.assertLessEqual(value, joint.range[1])


if __name__ == '__main__':
    unittest.main()
