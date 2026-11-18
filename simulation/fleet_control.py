"""Garden-specific traffic/crop coordination around Forma's unchanged runtime."""
import asyncio
import heapq
import math
import time

import numpy as np

from forma_core.control import ControlError
from forma_core.control.models import ActionCommand
from forma_core.control.runtime import MachineRuntime
from forma_core.control.tasks import MachineTaskRunner, TERMINAL

SEPARATION_MM = 800.


def point_segment_distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = dx*dx+dy*dy
    fraction = max(0., min(1., ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length)) if length else 0.
    return math.hypot(p[0]-a[0]-fraction*dx, p[1]-a[1]-fraction*dy)


def segment_distance(a, b, c, d):
    def cross(x, y):
        return x[0]*y[1]-x[1]*y[0]
    u, v = (b[0]-a[0], b[1]-a[1]), (d[0]-c[0], d[1]-c[1])
    determinant = cross(u, v)
    if abs(determinant) > 1e-8:
        offset = (c[0]-a[0], c[1]-a[1])
        t, s = cross(offset, v)/determinant, cross(offset, u)/determinant
        if 0 <= t <= 1 and 0 <= s <= 1:
            return 0.
    return min(point_segment_distance(a, c, d), point_segment_distance(b, c, d),
               point_segment_distance(c, a, b), point_segment_distance(d, a, b))


def plan_route(world, machine_id, goal):
    """Grid A* around peer bases and reserved corridors, in millimeters.

    This is a coarse fleet exclusion model, not whole-body collision planning.
    Planning/reservation run synchronously on the single owning event loop.
    """
    adapter = world.adapters[machine_id]
    start = (adapter.positions['base_x'], adapter.positions['base_y'])
    goal = tuple(goal)
    obstacles = []
    for key, other in world.adapters.items():
        if key == machine_id:
            continue
        p = (other.positions['base_x'], other.positions['base_y'])
        obstacles.append((p, p))
        route = world.routes.get(key, [])
        obstacles.extend(zip(route, route[1:]))

    def clear(a, b):
        return all(segment_distance(a, b, c, d) >= SEPARATION_MM-1e-6 for c, d in obstacles)

    if not clear(goal, goal):
        return None
    if clear(start, goal):
        return [start, goal]
    # The passing lane is above the beds. Bounds are the machine's declared axes.
    axes = {a.axis_id: a for a in adapter.definition.axes}
    xs = np.arange(axes['base_x'].minimum, axes['base_x'].maximum+1, 200.)
    ys = np.arange(axes['base_y'].minimum, axes['base_y'].maximum+1, 200.)
    grid = {(i, j): (float(x), float(y)) for i, x in enumerate(xs) for j, y in enumerate(ys)}
    valid = {key for key, value in grid.items() if clear(value, value)}
    # Virtual start/goal nodes connect to nearby visible grid points.
    links = {key for key in valid if math.dist(start, grid[key]) <= 350 and clear(start, grid[key])}
    frontier, costs, previous = [], {}, {}
    for key in links:
        costs[key] = math.dist(start, grid[key])
        previous[key] = None
        heapq.heappush(frontier, (costs[key]+math.dist(grid[key], goal), key))
    visited = set()
    while frontier:
        _, key = heapq.heappop(frontier)
        if key in visited:
            continue
        visited.add(key)
        here = grid[key]
        if math.dist(here, goal) <= 350 and clear(here, goal):
            path = [goal, here]
            while previous[key] is not None:
                key = previous[key]
                path.append(grid[key])
            path.append(start)
            path.reverse()
            # Remove redundant grid corners only when the shortcut stays clear.
            result = [path[0]]
            cursor = 0
            while cursor < len(path)-1:
                candidate = len(path)-1
                while candidate > cursor+1 and not clear(path[cursor], path[candidate]):
                    candidate -= 1
                result.append(path[candidate])
                cursor = candidate
            return result
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                neighbor = (key[0]+di, key[1]+dj)
                if (di == dj == 0) or neighbor not in valid or not clear(here, grid[neighbor]):
                    continue
                cost = costs[key]+math.dist(here, grid[neighbor])
                if cost < costs.get(neighbor, float('inf')):
                    costs[neighbor], previous[neighbor] = cost, key
                    heapq.heappush(frontier, (cost+math.dist(grid[neighbor], goal), neighbor))
    return None


class GardenRuntime(MachineRuntime):
    """Execute reserved waypoints within one feedback-backed Forma action."""
    def __init__(self, definition, adapter, *, clock=time.monotonic, package=None):
        self.waypoints = []
        super().__init__(definition, adapter, clock=clock, package=package)

    def _move(self, targets, rates, coordinated):
        self.waypoints.clear()
        if {'base_x', 'base_y'} <= targets.keys():
            goal = (targets['base_x'], targets['base_y'])
            route = self.adapter.world.routes.get(self.definition.machine_id)
            if not route or tuple(route[-1]) != goal:
                route = plan_route(self.adapter.world, self.definition.machine_id, goal)
                if route is None:
                    raise ControlError('route_busy')
                self.adapter.world.routes[self.definition.machine_id] = route
            self.waypoints = [({**targets, 'base_x': point[0], 'base_y': point[1]}, rates, coordinated) for point in route[1:]]
            targets, rates, coordinated = self.waypoints.pop(0)
        super()._move(targets, rates, coordinated)

    def _output(self):
        if self.state != 'ARMED':
            self.waypoints.clear()
        elif not self.plans and self.waypoints:
            targets, rates, coordinated = self.waypoints.pop(0)
            super()._move(targets, rates, coordinated)
        return super()._output()


class FleetTaskRunner(MachineTaskRunner):
    def __init__(self, registry, agent, directory, *, world, **kwargs):
        self.world = world
        self.dispatch_locks = {}
        super().__init__(registry, agent, directory, **kwargs)

    def _finish(self, task, status, reason, summary=None):
        if task.record['status'] in TERMINAL:
            return
        super()._finish(task, status, reason, summary)
        self.world.release(task.record['machine_id'])

    async def tool(self, task, name, inputs):
        self._require_active(task)
        lock = self.dispatch_locks.get(task.record['machine_id'])
        if name == 'finish_task' and isinstance(inputs, dict) and inputs.get('outcome') == 'completed' and lock and lock.locked():
            raise ControlError('task_completion_needs_evidence')
        if name != 'execute_action' or not isinstance(inputs, dict):
            return await super().tool(task, name, inputs)
        key = task.record['machine_id']
        async with self.dispatch_locks.setdefault(key, asyncio.Lock()):
            return await self._execute(task, name, inputs)

    async def _execute(self, task, name, inputs):
        machine = self._require_active(task)
        key = task.record['machine_id']
        # Use Forma's actual action resolver before reserving anything.
        try:
            command = ActionCommand(protocol_version=2, session_id=task.session, lease_id='preflight', seq=0,
                op='action', action_id=inputs.get('action_id'), parameters=inputs.get('parameters', {}))
            action, move = machine.action_execution.prepare(command, machine.adapter)
        except ValueError as error:
            raise ControlError(str(error)) from None
        action_id = action.action_id
        if action_id.startswith(('approach_bed_', 'pick_bed_')):
            bed = int(action_id.rsplit('_', 1)[1])-1
            if self.world.produce[bed] != 'available':
                raise ControlError('crop_not_available; observe and choose another crop')
            if self.world.crop_reservations[bed] not in (None, key):
                raise ControlError('crop_reserved_by_'+self.world.crop_reservations[bed])
            self.world.crop_reservations[bed] = key
        if action_id.startswith('retrieve_'):
            bed = int(action_id.rsplit('_', 1)[1])-1
            if self.world.produce[bed] != 'boxed' or self.world.owners[bed] != key:
                raise ControlError('crop_not_in_your_basket')
        goal = (move.targets.get('base_x', machine.adapter.positions['base_x']),
                move.targets.get('base_y', machine.adapter.positions['base_y']))
        waiting = False
        wait_started = time.monotonic()
        try:
            while True:
                self._require_active(task)
                route = plan_route(self.world, key, goal)
                if route is not None:
                    self.world.routes[key] = route
                    self.world.waiting.pop(key, None)
                    break
                if not waiting:
                    self._event(task, 'waiting', 'Waiting for the other rover to clear the route or unloading space; heartbeat maintained.')
                    waiting = True
                self.world.waiting[key] = 'peer route or occupied destination'
                if time.monotonic()-wait_started >= 15.:
                    raise ControlError('route_busy; observe peer positions and choose another destination or retry after the peer moves')
                await asyncio.sleep(.1)
            return await super().tool(task, name, inputs)
        finally:
            self.world.routes.pop(key, None)
            self.world.waiting.pop(key, None)


class FleetAgent:
    """One isolated SDK workspace/process per rover, with the shared task protocol."""
    def __init__(self, agents):
        self.agents = agents

    def availability(self):
        return next(iter(self.agents.values())).availability()

    async def run(self, task, invoke, progress):
        await self.agents[task['machine_id']].run(task, invoke, progress)
