# Agent world verification

Verified locally on Windows/Python 3.12 on 2026-11-18, using the sibling OpenForma
runtime at `0c2a2cff56e8e29f2f04576633a4ad67a5994492`.

## Two-rover shared world — latest verification

The live world now contains Amber (`garden-rover`) and Blue (`garden-rover-2`),
with independent joint bindings, SDK workspaces, tasks, baskets and docks in one
MuJoCo model/data pair. The shed docks are `[2350,1900]` and `[2350,2900]` mm.

**24 relevant tests passed:** six task/server regressions, five harvest/clearance
tests, eight original simulation tests, and five new fleet tests. Fleet coverage
includes shared inventory without duplication, independent joints/baskets, crop
claim rejection and release, cross-basket rejection, waypoint completion only at
the final destination, selected Stop while a peer continues, cancellation during
route waiting, Stop Both, and late cancellation not clearing a new task's claims.

The concurrent deterministic fleet run completed **15 actions per rover**:
tomato/carrot harvest, basket transport, full unloading sequence and distinct
return-home. It asserted at least **800 mm base-center separation on every control
iteration**, final stored crop positions, empty baskets and released claims/routes.
The fixture retries `route_busy`, matching the agent contract when the shared
counter is occupied longer than the 15-second wait window.

Python compilation, JavaScript bundling (browser imports external), and diff
checks passed. The fleet tests are included in the credential-free CI job;
remote CI has not been run for these local changes.

Browser checks at 1440×1000 and 390×844 confirmed both rover options, per-rover
task selection and camera selection, independent live task progress, shared crop
state and no mobile horizontal overflow. Reload during concurrent work retained
both task IDs and the selected rover. The final checked browser console had zero
errors/warnings.

Real concurrent browser tasks using `openai/gpt-5.5` both completed successfully:

| Rover | Task ID | Actions | Elapsed | Host heartbeats |
| --- | --- | --- | --- | --- |
| Amber | `a79876bffa5447dab2c7f6b60595b71d` | 15/15 | 190.107 s | 1,247 |
| Blue | `edbbfe8ca5be4d11a71f36aa35a6a678` | 15/15 | 128.361 s | 845 |

Amber delivered the tomato and Blue delivered the carrot to their matching
stationary bins. Both finished with empty baskets, no held crop, no owner,
disabled output and `mock-connected` at their distinct docks. Lettuce remains
available. Amber's journal records four traffic waits; it successfully retried
while Blue cleared the loading area. A late-run SSE capture recorded 1,745
samples with a minimum base-center distance of 1,000 mm (this capture starts
after departure; the every-tick 800 mm assertion belongs to the automated run).
Independent editable task drafts survived switching rovers, and the final idle
world's complete streamed transforms stayed unchanged across browser checks.
The server is left running with both rovers parked.

Local evidence under ignored `data/generated/agent-world/`:
`fleet-working-desktop.png`, `fleet-overview-desktop.png`, `fleet-mobile.png`,
`fleet-complete-desktop.png`, `fleet-complete-mobile.png`, `fleet-live-samples.json`,
`fleet-live-summary.json`, and the live task journals. `fleet-before-restart.png` captures the old single-rover
backend before replacement; the updated frontend required the backend restart.

This is coarse peer-base/path exclusion with a grid route planner, not general
whole-body collision physics or arm-to-arm collision validation.

## Accessible beds and shed storage — prior single-rover verification

The beds now have 90 cm depth (formerly 130 cm), a lower 18.5 cm soil surface,
and exposed harvest edges with targets 6 cm closer to the aisle. The arm first
approaches above the edge, descends to pick, and retraces that IK branch to lift.
The shed has an open loading counter with three color-coded stationary bins.
The rover basket is temporary transport; harvested vegetables are delivered to
their matching bins before parking.

**19 relevant tests passed**, including all six task/server tests, eight original
simulation tests, and five harvest tests. The strengthened reach regression also
passed separately after adding soil and basket-transfer coverage: it samples 81
positions on each of five joint-interpolated paths for each bed, including actual
gripper opening/closing. Conservative world-space mesh/box bounding gaps remain
above 5 mm against the bed, soil and exposed edge. This is a sampled geometric
check, not a continuous swept-collision guarantee or dynamic grasp validation.

The harvest test now transports all three crops, retrieves them individually
from the basket, deposits them into fixed storage, and drives away while checking
the stored crop coordinates remain unchanged. Stop/late-control and duplicate
harvest checks continue to pass. JavaScript syntax and diff checks passed.

Real browser task **`eb6feae2c52d4502bd6df918c87c363b`**, using `openai/gpt-5.5`,
completed **43/43 actions in 271.161 seconds** with **1,790 host heartbeats**:

- Three complete inspect/approach/pick/lift/basket/deposit sequences.
- Three complete dock/above-basket/retrieve/lift/above-storage/lower/release/clear
  unload sequences, followed by return-home.
- Final `stored_count=3`, `box_count=0`, no held crop, all crop statuses `stored`.
- Storage positions: tomatoes `[1980,610,320]`, lettuce `[2320,610,320]`, carrots
  `[2660,610,320]` mm. The rover finished at home `[2350,1300]` mm, released/disarmed.
- **6,059 live samples** observed storage counts rising 0 → 1 → 2 → 3.
- Reload during unloading retained the same task and produce state.
- Desktop 1440×1000 and mobile 390×844 checked; no mobile horizontal overflow.
  Follow-camera views were adjusted to avoid the shed posts/header during work.

The world was left parked with vegetables visible in the storage bins. Restart
the server to replenish the simulated crops; journals remain available.

Ignored local screenshots under `data/generated/agent-world/`:
`accessible-bed-harvest.png`, `unloading-storage-bins.png`,
`delivery-complete-desktop.png`, and `delivery-complete-mobile.png`.

## Vegetable picking and shed home — prior verification

The updated world has an open-front shed, visible mock charging hardware, a
parking pad at `[2350,1300]` mm, and one pickable crop per bed. The original eight
plants per bed remain decorative. Harvest state persists through motion and
browser reloads, but starts fresh when the host restarts.

Real browser task `7af99ec18d7a4531a250cd26844d306a` used `openai/gpt-5.5` and
completed **16/16 agent-selected actions in 117.63 seconds**, with **792 host
heartbeats**. For each of tomatoes, lettuce and carrots it inspected the bed,
picked, lifted, carried to the box, and deposited; it then returned to the shed.
All three final statuses were `boxed`, `box_count=3`, no item was held,
`at_home=true`, and the mock dock reported `mock-connected`. Ownership was released
and output disabled.

Browser observations captured **3,135 samples**, with **617/503/386 distinct
rendered crop positions** (rounded to millimeters) and 384/377/365 frames carrying
each respective crop. The real rendered crop geometry moved, not just a counter.
Desktop (1440×1000) and mobile (390×844) layouts were checked; mobile had no
horizontal overflow. The final desktop console had zero errors/warnings. The world was subsequently
restarted at the shed with fresh vegetables for the user; prior results are
labelled **Previous run** in the UI and their journals remain intact.

**18 relevant tests passed**: the original 14 listed below plus four new harvest
tests in `tests/test_harvest_actions.py`. These verify all crops following the
tool then their box slots, box contents remaining attached during return-home,
Stop and resume while carrying, duplicate pickup not creating another vegetable,
release away from the box not passing harvest completion, and shed geometry and
home stability. The shared IK refactor also passed the original harvest-demo
tests. JavaScript syntax and diff checks passed. CI now includes the new tests.

Local screenshots in `data/generated/agent-world/`:
`harvest-carrying-desktop.png`, `harvest-complete-desktop.png`, `harvest-complete-mobile.png`, and
`shed-home-desktop.png`. These are ignored local evidence, not hosted assets.

This is **kinematic proximity attachment**, not a contact-validated grasp. Charging
is mock status with decorative hardware; no electrical or battery simulation runs.

## Initial standby version — real-agent browser execution

Server: http://127.0.0.1:8080, default task mode. Worker: shared OpenCode SDK,
authenticated `openai/gpt-5.5`. Tasks were submitted using browser controls.

1. **Idle:** no task, disarmed, no owner; full streamed transforms unchanged across
   repeated observations while world ticks continued.
2. **Inspect tomatoes and return home** — task
   `982f0848f52f4fbc9e289edd36eade2a`, completed in **41.97 seconds**.
   - Agent inspected capabilities and selected `inspect_bed_1`, then `return_home`.
   - **2/2 actions completed**, **283 independent host heartbeats**.
   - Arrival feedback: `[-1000, 1000]` mm; final home: `[1800, 1300]` mm.
   - Report accurately identified eight simulated tomato plants from the fictional
     scene definition; no camera or physical crop-health claim.
   - Reload during outbound motion retained the same task ID and continued from
     X1745.75 to X1687.65 mm rather than restarting.
   - After reload, **859 live samples / 619 distinct rendered base positions**
     (rounded to millimeters) were recorded through completion.
   - Completion released control and disabled output.
3. **Stop during movement** — task `783453af99ec451d81e80f85c5f0344f`.
   - Clicked Stop after the agent started another tomato inspection.
   - Task cancelled, ownership cleared, output disabled. Full poses remained
     unchanged afterward at base X1681.70 mm.
4. **Return home from mobile** — task `59b96ffda9844081ab2a152ada44ad61`.
   - Completed, `at_home=true`, all arm joints at 0°; disarmed with no owner.
   - Full poses stable for the subsequent two-second check. World left running
     at home, waiting for the next user task.

Desktop 1440×1000 and mobile 390×844 rendered the actual garden/robot meshes and
task controls. Mobile had no horizontal overflow. Final browser console contained
zero errors/warnings. An initial missing favicon was fixed before the task run.

Local, ignored evidence under `data/generated/agent-world/`:

- `standby-desktop.png`
- `task-completed-desktop.png`
- `standby-mobile.png`
- `tasks/<task_id>.json` for each run above

## Automated checks

**14 relevant tests passed:**

```powershell
..\OpenForma\.venv\Scripts\python.exe -c "import unittest; suite=unittest.TestSuite(unittest.defaultTestLoader.discover('tests', pattern=p) for p in ['test_agent_world.py','test_browser_scene.py','test_farm_mission.py','test_garden_patrol.py','test_harvest_mission.py']); result=unittest.TextTestRunner(verbosity=2).run(suite); raise SystemExit(not result.wasSuccessful())"
node --check simulation/agent.js
```

The six new tests exercise idle/no model calls, feedback-based inspection,
remaining at the goal, subsequent return-home, Stop during motion, late-tool and
duplicate rejection, bounds, actual MuJoCo feedback reads, provider-error cleanup,
restart interruption, missing-worker viewing, and HTTP validation. The other eight
cover the original scene export, mission, mounted robot, and harvesting demo.
JavaScript syntax check passed. A credential-free CI job installs the pinned
shared runtime and runs the new integration tests; remote CI has not been run
for these local changes.

Full repository discovery ran **58 tests: 53 passed, 1 failed, 4 errored**. The
remaining checks were outside the changed integration:

- Two OI MCP tests could not import the optional `mcp` package.
- Viam tests could not import the optional `viam` package.
- A bundled-map test used Windows' default CP1252 decoding on a UTF-8 file.
- Frozen real-site scene reproduction differed in floating-point coordinates.

Those source/test files were not modified. A clean full-repository pass is not
claimed.

## Meaning of the result

This verifies task/control plumbing in a live kinematic world. MuJoCo computes
forward transforms; the adapter does not step dynamics. Inspection is privileged
scene metadata, and task-level goal satisfaction is agent-assessed using action
evidence. Physical walking, crop sensing, harvesting, and shared multi-robot
collision dynamics are not validated.
