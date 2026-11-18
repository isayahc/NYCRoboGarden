"""Garden-specific standby, action feedback, task lifecycle and HTTP regressions."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest

try:
    import httpx
    import numpy as np
    from forma_core.control import ControlError
    from simulation.agent_server import create_app
except ImportError:
    create_app = None


class Agent:
    def __init__(self):
        self.calls = 0
        self.tool = None
        self.behavior = self.wait

    async def wait(self, task, tool, progress):
        await asyncio.Event().wait()

    async def run(self, task, tool, progress):
        self.calls += 1
        self.tool = tool
        progress('ready', {'model': {'providerID': 'test', 'id': 'fixture'}})
        await self.behavior(task, tool, progress)


@unittest.skipIf(create_app is None, 'Install simulation dependencies, Forma[control], and httpx')
class AgentWorldTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.agent = Agent()
        self.app = create_app(agent=self.agent, output=self.temp.name)
        self.lifecycle = self.app.router.lifespan_context(self.app)
        await self.lifecycle.__aenter__()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://testserver')

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.lifecycle.__aexit__(None, None, None)
        self.temp.cleanup()

    async def state(self):
        return (await self.client.get('/api/state')).json()

    async def until(self, predicate, timeout=15):
        async with asyncio.timeout(timeout):
            while True:
                state = await self.state()
                if predicate(state):
                    return state
                await asyncio.sleep(.02)

    async def start(self, goal='Test goal'):
        response = await self.client.post('/api/tasks', json={'goal': goal})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_idle_ticks_and_browser_reads_never_call_agent_or_move(self):
        initial = await self.state()
        await asyncio.sleep(.25)
        for _ in range(100):
            self.app.state.machine.tick()
        after = await self.state()
        self.assertGreater(after['sequence'], initial['sequence'])
        self.assertEqual(after['transforms'], initial['transforms'])
        self.assertEqual(after['phase'], 'idle')
        self.assertIsNone(after['task'])
        self.assertFalse(after['telemetry']['output_enabled'])
        self.assertEqual(self.agent.calls, 0)
        scene = (await self.client.get('/api/scene')).json()
        self.assertTrue(scene)
        self.assertIn('A garden that waits', (await self.client.get('/')).text)

    async def test_inspection_uses_feedback_and_stays_at_goal_then_next_task_returns(self):
        action = 'inspect_bed_3'

        async def inspect(task, tool, progress):
            result = await tool('execute_action', {'action_id': action})
            self.assertEqual(result['evidence']['status'], 'completed')
            await tool('finish_task', {'outcome': 'completed', 'summary': 'Fixture verified arrival',
                                      'evidence_run_ids': [result['evidence']['run_id']]})
        self.agent.behavior = inspect
        first = await self.start('Inspect carrots and stay there')
        result = await self.until(lambda s: s['task']['status'] in {'completed', 'failed'})
        self.assertEqual(result['task']['status'], 'completed', result['task'])
        self.assertEqual(result['telemetry']['execution']['details']['base_mm'], [1000., 960.])
        self.assertTrue(result['telemetry']['execution']['details']['at_bed_3'])
        self.assertIsNone(result['telemetry']['owner'])
        self.assertFalse(result['telemetry']['output_enabled'])
        self.assertGreater(result['task']['heartbeat_count'], 0)
        await asyncio.sleep(.2)
        self.assertEqual((await self.state())['transforms'], result['transforms'])
        journal = (await self.client.get('/api/tasks/'+first['task_id'])).json()
        self.assertEqual(journal['provenance'], 'ideal-kinematics')
        self.assertEqual(journal['actions'][0]['evidence']['evidence']['positions'], {'base_x': 1000., 'base_y': 960.})
        self.assertTrue(all(v['measured'] is None for v in result['telemetry']['axes'].values()))
        action = 'return_home'
        await self.start('Now return home')
        result = await self.until(lambda s: s['task']['status'] in {'completed', 'failed'})
        self.assertEqual(result['task']['status'], 'completed', result['task'])
        self.assertTrue(result['telemetry']['execution']['details']['at_home'])
        self.assertEqual(self.agent.calls, 2)

    async def test_stop_freezes_inflight_motion_and_blocks_duplicate_and_late_tools(self):
        async def move(task, tool, progress):
            await tool('execute_action', {'action_id': 'inspect_bed_1'})
        self.agent.behavior = move
        await self.start()
        await self.until(lambda s: s['telemetry']['axes']['base_x']['simulated'] < 1750)
        duplicate = await self.client.post('/api/tasks', json={'goal': 'Duplicate'})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()['reason'], 'task_already_running')
        stopped = (await self.client.post('/api/tasks/stop')).json()
        self.assertEqual(stopped['status'], 'cancelled')
        state = await self.state()
        await asyncio.sleep(.2)
        self.assertEqual((await self.state())['transforms'], state['transforms'])
        self.assertIsNone(state['telemetry']['owner'])
        self.assertFalse(state['telemetry']['output_enabled'])
        with self.assertRaisesRegex(ControlError, 'task_not_active'):
            await self.agent.tool('execute_action', {'action_id': 'return_home'})
        evidence = (await self.client.get('/api/tasks/'+stopped['task_id'])).json()
        self.assertEqual(evidence['actions'][0]['evidence']['status'], 'interrupted')

    async def test_bounds_and_actual_mujoco_feedback(self):
        await self.start()
        await self.until(lambda s: s['task']['status'] == 'running')
        initial = self.app.state.adapter.data.qpos.copy()
        with self.assertRaises(ControlError):
            await self.agent.tool('execute_action', {'action_id': 'navigate', 'parameters': {'base_x': 9000., 'base_y': 1000.}})
        np.testing.assert_array_equal(initial, self.app.state.adapter.data.qpos)
        # Read must reflect MuJoCo qpos, not merely echo the commanded dictionary.
        self.app.state.adapter.data.qpos[0] = 1.234
        self.assertEqual(self.app.state.adapter.read().axes['base_x'].simulated, 1234.)
        self.assertEqual(self.app.state.adapter.positions['base_x'], 2350.)

    async def test_provider_failure_releases_control_and_journal_recovery(self):
        async def failure(task, tool, progress):
            raise RuntimeError('Test provider unavailable')
        self.agent.behavior = failure
        task = await self.start()
        result = await self.until(lambda s: s['task']['status'] == 'failed')
        self.assertIn('Test provider unavailable', result['task']['reason'])
        self.assertIsNone(result['telemetry']['owner'])
        self.assertEqual(result['task']['action_count'], 0)
        path = Path(self.temp.name)/'tasks'/(task['task_id']+'.json')
        record = json.loads(path.read_text())
        record.update(status='running', finished_at=None)
        path.write_text(json.dumps(record))
        restored = create_app(agent=Agent(), output=self.temp.name)
        self.assertEqual(restored.state.tasks.snapshot('garden-rover')['reason'], 'host_restarted')
        self.assertIsNone(restored.state.machine.owner)
        self.assertFalse(restored.state.adapter.enabled)

    async def test_missing_worker_and_bad_requests(self):
        app = create_app(output=Path(self.temp.name)/'unconfigured')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            self.assertFalse((await client.get('/api/state')).json()['runner']['available'])
            self.assertEqual((await client.post('/api/tasks', json={'goal': 'Go'})).status_code, 503)
        self.assertEqual((await self.client.post('/api/tasks', json={'goal': ''})).status_code, 422)
        self.assertEqual((await self.client.post('/api/tasks', json={'goal': 'Go', 'model': 'invalid'})).status_code, 422)
        self.assertEqual((await self.client.post('/api/tasks', json={'goal': 'Go'}, headers={'Origin': 'https://other.example'})).status_code, 403)


if __name__ == '__main__':
    unittest.main()
