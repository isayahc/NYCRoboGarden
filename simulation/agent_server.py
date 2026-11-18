"""Idle-by-default garden world using Forma's shared machine/task runtime."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from forma_core.control import ControlError, MachineRegistry
from forma_core.control.tasks import TERMINAL
from forma_core.control.opencode_worker import OpenCodeTaskAgent
from simulation.browser_scene import BrowserScene
from simulation.garden_machine import GardenMachine
from simulation.garden_world import GardenWorld
from simulation.fleet_control import FleetTaskRunner, FleetAgent, GardenRuntime
from simulation.server import ASSETS, DIRECTORY

ROOT = DIRECTORY.parent


class Goal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    goal: str = Field(min_length=1, max_length=2000)
    model: str | None = Field(default=None, min_length=3, max_length=200, pattern=r'^[^/\s]+/[^\s]+$')
    machine_id: str = 'garden-rover'


class UnconfiguredAgent:
    def availability(self):
        return dict(available=False, message='Set --task-worker to OpenForma/examples/control_studio/task_worker.mjs to enable tasks.')

    async def run(self, task, invoke, progress):
        raise RuntimeError(self.availability()['message'])


def create_app(*, worker=None, env_files=(), output=None, fps=30, agent=None):
    if not 1 <= fps <= 120:
        raise ValueError('Pose update rate must be between 1 and 120 Hz')
    output = Path(output or ROOT/'data/generated/agent-world')
    output.mkdir(parents=True, exist_ok=True)
    world = GardenWorld(robots=2)
    adapters = [GardenMachine(world, index) for index in range(2)]
    adapter = adapters[0]
    exported = BrowserScene(world.model, world.data)
    registry = MachineRegistry()
    machines = {}
    for member in adapters:
        runtime = GardenRuntime(member.definition, member, package=member.package())
        registry.add(runtime)
        machines[member.machine_id] = runtime
    machine = machines[adapter.machine_id]
    if agent is None:
        agent = FleetAgent({member.machine_id: OpenCodeTaskAgent(Path(worker), output/'agent-workspace'/member.machine_id,
            env_files=[*env_files, ROOT/'.env']) for member in adapters}) if worker else UnconfiguredAgent()
    tasks = FleetTaskRunner(registry, agent, output/'tasks', world=world, timeout_s=600)
    started = time.monotonic()
    world_started = datetime.now(timezone.utc)
    sequence = 0

    def member_state(member):
        task = tasks.snapshot(member.machine_id)
        active = bool(task and task['status'] not in TERMINAL)
        telemetry = machines[member.machine_id].snapshot()
        observation = member.observations()
        at_bed = next((i for i in range(len(observation['beds'])) if observation[f'at_bed_{i+1}']), None)
        action = (telemetry.get('action') or {}).get('action_id', '')
        unloading = active and action.startswith(('dock_to_unload_', 'above_basket_', 'retrieve_',
            'lift_from_basket_', 'above_storage_', 'lower_to_storage_', 'release_storage_', 'clear_storage_'))
        return dict(phase='working' if active else 'idle', machine_id=member.machine_id,
            machine_name=member.definition.name,
            active_bed=at_bed, active_crop=None,
            focus=((world.data.xpos[member.mount]+world.data.site_xpos[member.ik.tcp])/2).tolist(),
            telemetry=telemetry, task=task,
            task_from_previous_world=bool(task and datetime.fromisoformat(task['created_at']) < world_started),
            beds=observation['beds'], tasks=[], box_count=observation['box_count'],
            home=observation['home'], produce=observation['produce'], carried_bed=observation['carried_bed'],
            stored_count=observation['stored_count'], storage_bins=observation['storage_bins'], unloading=unloading,
            runner=agent.availability() if hasattr(agent, 'availability') else dict(available=True))

    def state(machine_id='garden-rover'):
        registry.get(machine_id)
        members = [member_state(member) for member in adapters]
        selected = next(member for member in members if member['machine_id'] == machine_id)
        return dict(**selected, mode='agent', total_elapsed=time.monotonic()-started, sequence=sequence,
            cycle=0, looping=False, simulated=True, pose_hz=fps,
            transforms=exported.poses(world.data), machines=members,
            active_tasks=sum(member['phase'] == 'working' for member in members))

    @asynccontextmanager
    async def lifespan(app):
        async def ticks():
            nonlocal sequence
            while True:
                for runtime in machines.values():
                    runtime.tick()
                sequence += 1
                await asyncio.sleep(machine.definition.timing.update_ms/1000)
        ticker = asyncio.create_task(ticks())
        try:
            yield
        finally:
            await tasks.close()
            ticker.cancel()
            await asyncio.gather(ticker, return_exceptions=True)

    app = FastAPI(title='Robo Garden · Agent world', lifespan=lifespan)
    app.state.machine, app.state.tasks, app.state.adapter = machine, tasks, adapter
    app.state.world, app.state.machines, app.state.registry = world, machines, registry

    @app.middleware('http')
    async def origin_guard(request: Request, call_next):
        origin = request.headers.get('origin')
        if origin and origin != f'{request.url.scheme}://{request.headers.get("host")}':
            return JSONResponse({'reason':'origin_not_allowed'}, status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(ControlError)
    async def control_error(request, error):
        return JSONResponse({'reason':error.reason}, status_code=409)

    @app.get('/api/scene')
    async def scene():
        return exported.document

    @app.get('/api/state')
    @app.get('/api/status')
    async def status(machine_id: str = 'garden-rover'):
        return state(machine_id)

    @app.get('/api/capabilities')
    async def capabilities(machine_id: str = 'garden-rover'):
        return registry.get(machine_id).action_execution.package.model_dump(mode='json')

    @app.post('/api/tasks')
    async def start_task(body: Goal):
        if hasattr(agent, 'availability') and not agent.availability()['available']:
            return JSONResponse({'reason':agent.availability()['message']}, status_code=503)
        return tasks.start(body.machine_id, body.goal, model=body.model)

    @app.post('/api/tasks/stop')
    async def stop_task(machine_id: str = 'garden-rover'):
        registry.get(machine_id)
        return tasks.cancel(machine_id)

    @app.post('/api/tasks/stop-all')
    async def stop_all():
        return [tasks.cancel(key) for key in machines]

    @app.get('/api/tasks/{task_id}')
    async def evidence(task_id: str):
        return tasks.get(task_id)

    @app.get('/api/events')
    async def events(request: Request):
        async def stream():
            while not await request.is_disconnected():
                yield 'data: '+json.dumps(state(), separators=(',', ':'))+'\n\n'
                await asyncio.sleep(1/fps)
        return StreamingResponse(stream(), media_type='text/event-stream')

    @app.get('/favicon.ico')
    async def favicon():
        return Response(status_code=204)

    @app.get('/assets/mesh/{mesh_id}.bin')
    async def mesh(mesh_id: int):
        if mesh_id not in exported.meshes:
            return Response(status_code=404)
        return Response(exported.meshes[mesh_id], media_type='application/octet-stream')

    assets = {**ASSETS, '/': (DIRECTORY/'agent_dashboard.html', 'text/html; charset=utf-8'),
              '/agent.js': (DIRECTORY/'agent.js', 'text/javascript; charset=utf-8')}

    @app.get('/{path:path}')
    async def asset(path: str):
        item = assets.get('/'+path)
        if item is None:
            return Response(status_code=404)
        return FileResponse(item[0], media_type=item[1])

    return app
