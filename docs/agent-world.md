# Task-driven garden world

Two mounted ASTRA + SO-101 rovers share one authoritative MuJoCo model/data pair:
Amber (`garden-rover`) and Blue (`garden-rover-2`). Each has independent joints,
tasks, a transport basket, and a home dock. Select a rover in the browser and
assign a goal when ready. No task worker or model calls occur while idle.

## Setup

Requires Python 3.11+ (tested on 3.12), Git and npm. The existing robot meshes
and browser libraries are included. From `mapped-assembly`, if OpenForma is not
already present:

```bash
git clone --branch feature/control-studio-firmware-sil https://github.com/Mapped-Assembly/OpenForma
```

The shared runtime/worker was verified at OpenForma commit
`0c2a2cff56e8e29f2f04576633a4ad67a5994492`; that revision is pinned in garden CI.
From `NYCRoboGarden`, with your Python environment activated:

```bash
python -m pip install -r requirements-simulation.txt
python -m pip install -e "../OpenForma[control]"
npm --prefix ../OpenForma/examples/control_studio ci
python -m simulation.server --task-worker ../OpenForma/examples/control_studio/task_worker.mjs
```

`npm ci` installs the shared worker's pinned SDK and local Bun binary. No garden
JavaScript build is needed. `FORMA_TASK_WORKER` can replace `--task-worker`.
Without a worker the garden still opens, with task submission disabled.

Put provider credentials in the ignored garden `.env`, for example:

```dotenv
OPENAI_API_KEY=your-own-key
FORMA_TASK_MODEL=openai/your-enabled-model
```

Use a model available to that API account. The browser's optional provider/model
field overrides the configured model for that task. The verified local run used
`openai/gpt-5.5`; model access varies by account.

You can reuse an existing private file with `--env-file ../OpenForma/.env`.
The worker loads process environment, then explicit `--env-file` files in order,
then garden `.env`, then worker-adjacent `.env.task`; later **nonempty** values
override earlier ones. Credentials remain server-side. Restart is not needed
when changing these files: each task reloads them.

On the current Windows workspace, using the existing Forma environment:

```powershell
..\OpenForma\.venv\Scripts\python.exe -m simulation.server --port 8080 --task-worker ../OpenForma/examples/control_studio/task_worker.mjs --env-file ../OpenForma/.env
```

Open http://127.0.0.1:8080. This is a local operator interface; the default host
is loopback. The independently running OpenForma Studio can remain on port 8766.

## Assigning work

Select **Amber** or **Blue** before submitting. Both may run tasks concurrently;
for example, ask Amber to harvest and deliver the tomato, and Blue the carrot.
Task drafts and progress are separate, and the selected rover survives reloads.
**Stop selected** freezes only that rover; **Stop both rovers** cancels both tasks.

- **Harvest vegetables:** collects each remaining pickable vegetable, delivers it
  to its crop-specific shed storage bin, then parks at home.
- **Pick tomato:** harvests bed 1 and delivers it to the tomato bin.
- **Unload basket:** delivers currently boxed crops to their storage bins.
- **Survey garden:** visits the three beds and returns home.
- **Return home:** parks Amber at `[2350,1900]` or Blue at `[2350,2900]` mm
  inside the shed and stows its arm.
- Custom goals can use `navigate`, `inspect_bed_1/2/3`, `pick_bed_N`, `lift_bed_N`,
  `approach_bed_N`, `carry_to_box`, `deposit_bed_N`, the unload sequence below,
  `move_arm`, and `return_home`.

Navigation is bounded to the north aisle and shed: X −1500…2800 mm, Y 950…3200 mm,
at up to 350 mm/s per axis. Arm values are degrees within the source URDF's joint
limits. Inspection requires verified arrival and a 0.5-second dwell. Ask for
returning home explicitly; otherwise completion leaves the robot at its last pose.

### Picking and the charging shed

Each bed has **one pickable vegetable** planted in its central opening, alongside four
decorative plants in a single accessible row. Agent-world beds are 90 cm wide
and 20 cm deep, with a 25 cm soil surface. Plants sit at Y610 mm with X offsets
−320, −170, +170 and +320 mm from the bed center; the rover can align with each
plant along the aisle instead of reaching over a rear row. Observations include
plant positions and their corresponding aisle access waypoints. There are no
pickup platforms: the tomato grows on a persistent stem, the full-sized lettuce
sits at soil level, and the carrot root starts underground and emerges on lifting.
Grasp points are `[bed_x, 610, 370]` mm for the tomato and
`[bed_x, 610, 320]` mm for lettuce and carrot. The rover stays in
the north aisle at Y960 mm. For bed N, the agent uses
`inspect_bed_N` → `approach_bed_N` → `pick_bed_N` → `lift_bed_N` →
`carry_to_box` → `deposit_bed_N`. Joint-limited IK supplies the poses; Forma moves
the joints and verifies carrying, raised height, and boxed feedback.

Approach opens the fingers above the planted crop before descending. Lift
retraces the same IK branch. Sampled arm/bed clearance tests include the soil,
gripper opening/closing, and approach from both stowed and basket poses.
This is a sampled kinematic clearance check, not continuous collision avoidance.

Closing the fingers near an available item attaches it to the tool in simulation.
The item follows the tool until released near the box, then stays in its own box
slot while the rover moves. Opening elsewhere marks it dropped, not harvested.
`deposit_bed_N` opens the fingers, so `carry_to_box` must finish first. Likewise,
deposit a held crop before `return_home`, which opens the gripper while stowing.
Stop freezes the arm **and held produce**; a subsequent task can continue the lift
and deposit. Harvested crops do not respawn or increment the count a second time.

### Where harvested vegetables go

The rover's basket is a **transport container**, not permanent storage. Three
color-coded bins at the shed's open loading counter are the destination:
tomatoes (red), lettuce (green), carrots (orange). Their centers are
`[1980,610,300]`, `[2320,610,352]`, and `[2660,610,390]` mm at the crop-specific
release heights. Release and basket-slot heights account for each crop's full
geometry so the roots and leaves do not sink through the container floors.
The transport basket is widened to fit the full-sized crops. The south shed rails
are removed at the counter so the arm can reach without crossing a wall.

After transporting boxed crop N, the agent uses:

1. `dock_to_unload_N`: align beside its bin at Y1000 mm and stow the arm.
2. `above_basket_N`: open the gripper above the crop's basket slot.
3. `retrieve_N`: descend and attach that boxed crop.
4. `lift_from_basket_N`: lift clear of the transport basket.
5. `above_storage_N`: carry above its stationary bin.
6. `lower_to_storage_N`: lower into the bin.
7. `release_storage_N`: open and verify `stored_bed_N`.
8. `clear_storage_N`: raise the empty hand before moving away.

Stored crops remain at the shed when the rover leaves. Telemetry distinguishes
`available`, `carried`, `boxed`, `stored`, and `dropped`; the UI displays separate
transport and delivered counts. A release away from both the basket and the
matching storage bin cannot count as delivery. Basket retrieval is enabled only
at the matching crop's unload dock. The full three-crop harvest/delivery/park
sequence uses 43 declared actions and has a 10-minute task timeout.

The expanded home shed includes two colored floor pads, an open entrance, slatted
side, open loading counter, translucent roof, and two fake chargers with screens,
ports and cables. `home.charging` reports
`mock-connected` at the parking waypoint and `away` otherwise. There is no battery,
electrical connection, or physical charging simulation. The rover starts here
and waits here after a requested return-home.

Run starts one task on the selected rover, acquires control and launches its worker. Stop cancels it,
releases/disarms and preserves the current pose. Late worker commands are rejected.
There is no background patrol, automatic repeat, or task queue. Refreshing or
closing a browser does not cancel the task. Reopen it to see the same progress.

Journals are under `data/generated/agent-world/tasks/`; **View execution evidence**
opens the full record, including the model, declared package/hash, actions,
completion evidence and simulated observations. Provider errors fail the task and
release control; they never trigger a scripted fallback.

On host restart, unfinished journals become `interrupted`; tasks are not resumed.
The scene itself starts fresh at the shed with three available vegetables (pose
and harvest persistence across host restarts is not implemented). Restart the
server to replenish a harvested garden. `--output PATH` selects another
journal/workspace directory. Completed journals remain historical evidence.

## Runtime ownership

- `simulation/garden_world.py` owns shared model/data, inventory, crop ownership,
  crop reservations and traffic reservations. It alone synchronizes produce poses.
- `simulation/garden_machine.py` binds the existing garden to a Forma machine
  package per rover and reads actual MuJoCo `qpos`/site transforms as simulated
  feedback. Blue's model names use `rover2_`; adapters only write their own joints.
- `simulation/agent_server.py` owns the world and schedules Forma ticks at the
  machine's configured interval (20 ms by default; soft real-time).
- Forma's shared `MachineTaskRunner` maintains independent heartbeats, ownership,
  cancellation and durable task evidence. Each rover's separate Bun/OpenCode SDK process
  chooses actions using `inspect_machine`, `observe`, `execute_action`, and
  `finish_task`. Workspaces are isolated under `agent-workspace/<machine_id>`.
- `simulation/fleet_control.py` extends that runner with crop claims and traffic
  scheduling, and extends the runtime to execute reserved route waypoints within
  one feedback-backed action. A 200 mm grid A* planner keeps base centers at least
  800 mm apart, reserving entire active path corridors. Stationary peers remain
  obstacles; unloading docks therefore serialize access to the shared counter.
  Blocked requests wait with heartbeats, then report `route_busy` after 15 seconds
  so the agent can observe and retry or choose another destination. Stop releases
  claims/routes, but the stopped rover remains an obstacle at its frozen position.
- The browser receives poses over SSE (30 Hz requested by default), interpolates
  them with a 100 ms buffer, and renders the shared geometry with Three.js.

One loop owns one model/data pair. Each arm is rigidly mounted to its own rover.
Crop availability and stored counts are shared; basket counts and carrying flags
are per rover. An approach/pick claims an available crop until task completion or
Stop; a rover cannot retrieve a crop from its peer's basket. Stopping does not
discard held or boxed produce. The standalone `GardenMachine()` test fixture still
uses one rover and the original `[2350,1300]` home.

## Observation and simulation scope

The adapter calls `mj_forward`, not `mj_step`: base travel, leg animation and arm
poses are kinematic. Evidence is labelled `ideal-kinematics` and
`simulated-ground-truth`; measured physical values remain null.
Inspection reports the fictional scene's crop labels, eight plants per bed and
known coordinates. It does not infer health, ripeness or yield from camera images.
Picking uses proximity-based kinematic attachment and slot placement, not grasp
contact or gravity. Fleet planning provides coarse base separation, not whole-body
collision avoidance, arm-to-arm planning, walking dynamics or general obstacle
physics. Watering and balancing are not supported. The original timed harvest animation remains a separate
`--scripted-demo` mode.

## Endpoints and checks

- `GET /api/scene`, `/assets/mesh/{id}.bin`: shared geometry.
- `GET /api/state`, `/api/status`, `/api/events`: live state or SSE, including
  `machines` and `active_tasks`. State/status accept `?machine_id=garden-rover-2`.
- `GET /api/capabilities?machine_id=garden-rover-2`: selected action package.
- `POST /api/tasks`: `{"machine_id":"garden-rover-2", "goal":"Inspect carrots", "model":null}`.
- `POST /api/tasks/stop?machine_id=garden-rover-2`: stop the selected task.
- `POST /api/tasks/stop-all`: cancel both tasks.
- `GET /api/tasks/{task_id}`: durable evidence.

Omitting `machine_id` retains the original Amber API default.

```bash
python -m pip install httpx
python -m unittest discover -s tests -p test_agent_world.py -v
python -m unittest discover -s tests -p test_harvest_actions.py -v
python -m unittest discover -s tests -p test_garden_fleet.py -v
python -m unittest discover -s tests -p test_browser_scene.py -v
```

The six garden integration tests cover stable idle/no agent calls, feedback-backed
arrival, remaining at the goal, subsequent return-home, motion Stop/late tools,
duplicate tasks, bounds, provider failure, restart recovery and HTTP validation.
They inject a deterministic test agent and require no model credentials.
Five additional harvest tests verify all three crops reaching the basket, then
their fixed storage bins, stored crops staying behind when the rover leaves,
Stop/resume with a held crop, no duplicate harvest, incorrect release failing
completion, shared shed geometry/home pose, and sampled arm-to-bed clearance.
Five fleet tests cover shared geometry/inventory, independent joints/baskets,
waypoint completion, conflicting crop claims, cancellation while waiting, Stop
isolation, Stop Both, and concurrent two-crop harvest/delivery/return-home with
base-separation assertions throughout the accelerated control run.
See [local verification](agent-world-verification.md) for the real-agent browser run.
