"""Shared-world fleet regressions using real Forma tasks and accelerated clocks."""
import asyncio
import math
import tempfile
import unittest

try:
    import httpx
    import numpy as np
    from forma_core.control import ControlError
    from simulation.agent_server import create_app
    from simulation.fleet_control import plan_route, point_segment_distance, SEPARATION_MM
except ImportError:
    create_app = None


AMBER, BLUE = 'garden-rover', 'garden-rover-2'


class Agent:
    def __init__(self):
        self.tools = {}
        self.behavior = self.wait

    async def wait(self, task, tool):
        await asyncio.Event().wait()

    async def run(self, task, tool, progress):
        self.tools[task['machine_id']] = tool
        progress('ready', {'model': {'providerID': 'test', 'id': 'fleet'}})
        await self.behavior(task, tool)


@unittest.skipIf(create_app is None, 'Install simulation, Forma control and httpx')
class FleetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.agent = Agent()
        self.app = create_app(agent=self.agent, output=self.temp.name)
        self.world = self.app.state.world
        self.runner = self.app.state.tasks
        self.machines = self.app.state.machines
        self.now = 0.
        for machine in self.machines.values():
            machine.clock = lambda: self.now
            machine.started = machine.last_tick = machine.last_valid = 0.
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')

    async def asyncTearDown(self):
        await self.runner.close()
        await self.client.aclose()
        self.temp.cleanup()

    async def start(self, key):
        result = await self.client.post('/api/tasks', json={'machine_id': key, 'goal': 'Fleet fixture'})
        self.assertEqual(result.status_code, 200, result.text)
        await asyncio.sleep(0)
        return result.json()

    async def pump(self, predicate, seconds=300):
        for _ in range(int(seconds/.02)):
            self.now += .02
            for task in self.runner.tasks.values():
                if task.session:
                    self.runner._command(task, 'heartbeat')
            for machine in self.machines.values():
                machine.tick()
            a, b = (machine.adapter.observations()['base_mm'] for machine in self.machines.values())
            self.assertGreaterEqual(math.dist(a, b), SEPARATION_MM-1e-5)
            if predicate():
                return
            await asyncio.sleep(.001)
        self.fail('Fleet predicate did not finish: '+str({k: self.runner.snapshot(k) for k in self.machines}))

    async def test_shared_world_independent_pose_baskets_and_inventory(self):
        a, b = (machine.adapter for machine in self.machines.values())
        self.assertIs(a.model, b.model)
        self.assertIs(a.data, b.data)
        self.assertNotEqual(a.root, b.root)
        self.assertEqual(a.observations()['base_mm'], [2350., 1900.])
        self.assertEqual(b.observations()['base_mm'], [2350., 2900.])
        self.assertGreaterEqual(a.model.geom('mock_charge_port_2').id, 0)
        self.world.produce[:] = ['boxed', 'available', 'boxed']
        self.world.owners[:] = [AMBER, None, BLUE]
        self.world.sync_produce()
        before = b.data.qpos[b.root:].copy()
        blue_crop = b.data.mocap_pos[b.items[2]].copy()
        a.apply({'base_x': 1200., 'arm_1': 15.}, True)
        np.testing.assert_array_equal(b.data.qpos[b.root:], before)
        np.testing.assert_array_equal(b.data.mocap_pos[b.items[2]], blue_crop)
        np.testing.assert_allclose(a.data.mocap_pos[a.items[0]], a._box_slot(0))
        self.assertEqual(a.observations()['box_count'], 1)
        self.assertEqual(b.observations()['box_count'], 1)
        self.assertFalse(b.observations()['boxed_bed_1'])
        self.world.produce[0] = 'stored'
        self.world.sync_produce()
        a.apply({'base_x': 900.}, True)
        np.testing.assert_allclose(a.data.mocap_pos[a.items[0]], a.storage[0])
        self.assertEqual(b.observations()['stored_count'], 1)

    async def test_waypoints_do_not_complete_at_first_corner(self):
        route = plan_route(self.world, BLUE, (1000., 960.))
        self.assertGreater(len(route), 2)  # Amber's dock blocks the direct line.
        for start, end in zip(route, route[1:]):
            self.assertGreaterEqual(point_segment_distance((2350., 1900.), start, end), SEPARATION_MM)
        await self.start(BLUE)
        action = asyncio.create_task(self.agent.tools[BLUE]('execute_action', {'action_id': 'inspect_bed_3'}))
        await self.pump(lambda: bool(self.machines[BLUE].waypoints))
        pending = len(self.machines[BLUE].waypoints)
        await self.pump(lambda: len(self.machines[BLUE].waypoints) < pending)
        self.assertFalse(action.done())
        self.assertEqual(self.machines[BLUE].action_execution.snapshot()['status'], 'running')
        await self.pump(action.done)
        self.assertEqual((await action)['evidence']['status'], 'completed')
        self.assertEqual(self.machines[BLUE].adapter.observations()['base_mm'], [1000., 960.])

    async def test_crop_claim_conflict_stop_release_and_cross_basket_rejection(self):
        await self.start(AMBER)
        await self.start(BLUE)
        claim = asyncio.create_task(self.agent.tools[AMBER]('execute_action', {'action_id': 'approach_bed_1'}))
        await self.pump(lambda: self.world.crop_reservations[0] == AMBER)
        with self.assertRaisesRegex(ControlError, 'crop_reserved_by'):
            await self.agent.tools[BLUE]('execute_action', {'action_id': 'approach_bed_1'})
        self.world.produce[2], self.world.owners[2] = 'boxed', AMBER
        with self.assertRaisesRegex(ControlError, 'crop_not_in_your_basket'):
            await self.agent.tools[BLUE]('execute_action', {'action_id': 'retrieve_3'})
        stopped = await self.client.post('/api/tasks/stop?machine_id='+AMBER)
        self.assertEqual(stopped.json()['status'], 'cancelled')
        await self.pump(claim.done)
        await asyncio.gather(claim, return_exceptions=True)
        self.assertIsNone(self.world.crop_reservations[0])
        self.assertEqual(self.runner.snapshot(BLUE)['status'], 'running')
        self.assertTrue(self.machines[BLUE].enabled)
        # A late cancellation from the previous task must not release new claims.
        old = self.runner.tasks[stopped.json()['task_id']]
        await self.start(AMBER)
        self.world.crop_reservations[0] = AMBER
        self.runner._finish(old, 'interrupted', 'worker_cancelled')
        self.assertEqual(self.world.crop_reservations[0], AMBER)

    async def test_waiting_cancellation_selected_stop_and_stop_both(self):
        await self.start(AMBER)
        await self.start(BLUE)
        blocked = asyncio.create_task(self.agent.tools[BLUE]('execute_action', {
            'action_id': 'navigate', 'parameters': {'base_x': 2350., 'base_y': 1900.}}))
        moving = asyncio.create_task(self.agent.tools[AMBER]('execute_action', {'action_id': 'inspect_bed_1'}))
        await self.pump(lambda: BLUE in self.world.waiting and self.machines[AMBER].adapter.positions['base_x'] < 2200.)
        await self.client.post('/api/tasks/stop?machine_id='+BLUE)
        frozen = self.world.data.qpos[self.machines[BLUE].adapter.root:].copy()
        before = self.machines[AMBER].adapter.positions['base_x']
        await self.pump(lambda: blocked.done() and self.machines[AMBER].adapter.positions['base_x'] < before-100.)
        np.testing.assert_array_equal(frozen, self.world.data.qpos[self.machines[BLUE].adapter.root:])
        await asyncio.gather(blocked, return_exceptions=True)
        self.assertNotIn(BLUE, self.world.waiting)
        self.assertNotIn(BLUE, self.world.routes)
        await self.client.post('/api/tasks/stop-all')
        await self.pump(moving.done)
        await asyncio.gather(moving, return_exceptions=True)
        self.assertTrue(all(not machine.enabled for machine in self.machines.values()))
        self.assertFalse(self.world.routes)
        self.assertEqual((await self.client.get('/api/state?machine_id='+BLUE)).json()['machine_id'], BLUE)
        self.assertEqual((await self.client.post('/api/tasks', json={'machine_id': 'missing', 'goal': 'No'})).status_code, 409)

    async def test_simultaneous_harvest_delivery_and_return_to_distinct_docks(self):
        async def harvest(task, tool):
            bed = 1 if task['machine_id'] == AMBER else 3
            sequence = [f'{step}_bed_{bed}' for step in ('inspect', 'approach', 'pick', 'lift')]
            sequence += ['carry_to_box', f'deposit_bed_{bed}']
            sequence += [f'{step}_{bed}' for step in ('dock_to_unload', 'above_basket', 'retrieve',
                'lift_from_basket', 'above_storage', 'lower_to_storage', 'release_storage', 'clear_storage')]
            sequence += ['return_home']
            ids = []
            for action in sequence:
                for attempt in range(10):
                    try:
                        result = await tool('execute_action', {'action_id': action})
                        break
                    except ControlError as error:
                        if not error.reason.startswith('route_busy') or attempt == 9:
                            raise
                self.assertEqual(result['evidence']['status'], 'completed', (action, result))
                ids.append(result['evidence']['run_id'])
            await tool('finish_task', {'outcome': 'completed', 'summary': 'Delivered and parked', 'evidence_run_ids': ids})
        self.agent.behavior = harvest
        await self.start(AMBER)
        await self.start(BLUE)
        await self.pump(lambda: all(self.runner.snapshot(key)['status'] in {'completed', 'failed'} for key in self.machines), seconds=500)
        for key, machine in self.machines.items():
            record = self.runner.snapshot(key)
            self.assertEqual(record['status'], 'completed', record)
            self.assertEqual(record['action_count'], 15)
            self.assertTrue(machine.adapter.observations()['at_home'])
            self.assertEqual(machine.adapter.observations()['box_count'], 0)
            self.assertFalse(machine.enabled)
        self.assertEqual(self.world.produce, ['stored', 'available', 'stored'])
        self.assertEqual(self.world.owners, [AMBER, None, BLUE])
        np.testing.assert_allclose(self.world.data.mocap_pos[self.world.items][[0, 2]], self.world.storage[[0, 2]])
        self.assertEqual(self.world.crop_reservations, [None]*3)
        self.assertFalse(self.world.routes)


if __name__ == '__main__':
    unittest.main()
