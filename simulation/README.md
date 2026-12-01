# Validate MAMBA with ArduCopter SITL

MAMBA exposes four tools by default: `ping`, `get_vehicle_status`, `get_vehicle_information` and `get_vehicle_telemetry(fields)`. An explicit simulation navigation profile adds `arm`, `disarm`, `takeoff`, `land` and `return_to_launch` for nine tools total.

Use the manual walkthrough below for a read-only connection check. The separate automated harnesses launch their own disposable simulators and collect independent acceptance evidence:

| Scenario | Harness | SITL instance | Behavior |
| --- | --- | --- | --- |
| Information/telemetry — MAMBA-26/27 | `tests/simulation/validate_read_only.py` | 31 | Stationary/disarmed; checks wire values, missing topics, cancellation and link recovery |
| Basic navigation — MAMBA-3 / F3 | `tests/simulation/validate_navigation.py` | 32 | Arms/disarms, takes off to 5 m, lands and performs a separate RTL sortie |
| MAVLink-M compatibility — MAMBA-28/29 | `tests/simulation/validate_mavlink_m.py` | 32 | Stationary/disarmed; checks pinned XML and two-way own-position wire compatibility |

Run the harnesses sequentially: navigation and MAVLink-M share instance **32**. They do not attach to an existing vehicle. Gazebo, production payload support and hardware acceptance remain outside these scenarios.

## 1. Set up ArduPilot and MAMBA

Use Linux/Ubuntu or WSL2, keeping SITL, MAVProxy and MAMBA in the same network namespace for the loopback examples. Install Git, Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/). The examples use `~/ardupilot` and `~/projects/MAMBA`; reuse existing checkouts and adjust paths.

For a new ArduPilot checkout, install its Ubuntu prerequisites and build SITL. Record the chosen revision; a moving development branch is not a reproducible version pin. See the [ArduPilot build guide](https://ardupilot.org/dev/docs/building-setup-linux.html).

```bash
git clone --recurse-submodules https://github.com/ArduPilot/ardupilot.git ~/ardupilot
cd ~/ardupilot
Tools/environment_install/install-prereqs-ubuntu.sh -y
. ~/.profile
./waf configure --board sitl
./waf copter
```

The build should produce `~/ardupilot/build/sitl/bin/arducopter`. MAVProxy must be on `PATH` for the manual walkthrough; the automated harnesses do not require it or a graphical GCS. For a new MAMBA checkout:

```bash
mkdir -p ~/projects
git clone https://github.com/MAMBA-MCP/MAMBA.git ~/projects/MAMBA
cd ~/projects/MAMBA
uv sync --locked --group simulation
```

Use the checkout containing the feature you want to test; a fresh clone's default branch may differ from your working branch. If uv is not on `PATH`, use its absolute path. When an ArduPilot virtual environment is active, use a separate shell for MAMBA or prefix its uv commands with `env -u VIRTUAL_ENV`.

## 2. Start SITL and route MAVLink for the manual check

Start a quadrotor with MAVProxy, or use an existing isolated SITL session for this manual read-only check. See the [ArduPilot SITL guide](https://ardupilot.org/dev/docs/using-sitl-for-ardupilot-testing.html).

```bash
cd ~/ardupilot/ArduCopter
../Tools/autotest/sim_vehicle.py -v ArduCopter -f quad
```

At the **MAVProxy prompt**, inspect `output`. Add the MAMBA destination only if it is missing:

```text
output add 127.0.0.1:14540
output
```

Check the system ID with `param show MAV_SYSID`; older firmware uses `param show SYSID_THISMAV`. The MAMBA configuration below expects `1`.

Loopback applies when MAVProxy and MAMBA share a network namespace. A Windows destination on port `14550` is a different endpoint from `127.0.0.1:14540` inside WSL. For a read-only connection across a VM/container boundary, use reachable addresses and record routing/port forwarding. Command mode requires a literal loopback endpoint and an operator-isolated simulator.

## 3. Configure and connect the MCP client

The [checked-in example](../config/vehicle.example.toml) binds **`0.0.0.0:14540`**, listening on all local IPv4 interfaces for expected system ID `1`. It works as a read-only discovery example but cannot enable navigation unchanged.

For this same-host SITL walkthrough, create `/tmp/mamba-vehicle-sitl.toml`:

```toml
[vehicle]
connection_url = "udpin://127.0.0.1:14540"
system_id = 1
```

Configure the MCP client to launch the server over stdio, expanding `~` to absolute paths in the client settings:

```bash
~/projects/MAMBA/.venv/bin/python ~/projects/MAMBA/src/mamba/server.py \
  --config /tmp/mamba-vehicle-sitl.toml
```

This launches the **four-tool** catalog. The client owns the server subprocess; avoid a competing manually launched listener on port `14540`. Restart the subprocess after changing configuration. Client-specific setup is covered in the [manual Codex acceptance guide](../tests/simulation/README.md#4-connect-the-codex-mcp-harness); use the loopback config path above for this walkthrough. See the [connection runbook](../docs/runbooks/connection.md) for transport details.

## 4. Validate the four read-only tools

Keep the manual test disarmed. Wait for `connected`, then allow the GPS and estimator to settle before assessing readings.

| Tool | Arguments | Passing result |
| --- | --- | --- |
| `ping` | `{}` | `pong` confirms MCP responsiveness |
| `get_vehicle_status` | `{}` | `state` is `connected`, `system_id` matches and `discovered_system_ids` contains it |
| `get_vehicle_information` | `{}` | Identification/version sections and explicit errors; compare available flight version numbers to SITL |
| `get_vehicle_telemetry` | `{"fields":["position","velocity","battery","gps","health","flight_state"]}` | All six requested categories present with individual receipt times and no category errors in this nominal check |

Compare coordinates, absolute/relative altitude, near-zero stationary NED velocity, battery voltage/charge, GPS fix/satellite count and health against the simulator/GCS. Positive down velocity means descent. In the stationary test, `flight_state` should show `armed=false`, `in_air=false` and `landed_state="ON_GROUND"`; the SDK flight-mode name depends on the selected mode. `is_armable` is not armed state or authorization.

Unknown optional battery measurements can be `null`. `received_at` is receipt/assembly time, not sensor measurement time or a guarantee of freshness. Categories and the components of `flight_state` are not atomic snapshots.

Repeat with `{"fields":["battery"]}` and confirm only battery appears. An empty selection should fail validation; `ping` should still work. The [vehicle data runbook](../docs/runbooks/vehicle-data.md) lists fields, units, partial errors and cleanup behavior.

For reconnect testing **in this read-only mode**, temporarily remove the test MAVProxy output by its listed address/index, poll until loss is reported, and confirm `ping` still responds. Restore the route and verify the same process recovers and serves telemetry. In navigation mode, a link change after control begins blocks further actions until reconciliation and deliberate restart.

## 5. Enable optional navigation on isolated SITL

Only use this mode when the operator has ensured no physical vehicle is bridged to the endpoint. Loopback and the profile's SITL label do not authenticate a simulator. For a reproducible flight test, prefer the owned-simulator harness in the next section.

For an existing isolated SITL, append the navigation profile to the client launch command:

```bash
~/projects/MAMBA/.venv/bin/python ~/projects/MAMBA/src/mamba/server.py \
  --config /tmp/mamba-vehicle-sitl.toml \
  --navigation-config ~/projects/MAMBA/config/navigation.sitl.toml
```

Restart the client-managed server and verify **nine tools**. An invalid profile leaves actions discoverable but disabled. The operator/GCS must select GUIDED before arming and supply the required state updates; MAMBA does not change modes or stream rates as setup, or disable pre-arm checks.

| Action tool | Arguments | Required observed state |
| --- | --- | --- |
| `arm` | `{}` | Disarmed, on ground, GUIDED, launch-ready and armable |
| `disarm` | `{}` | Armed and confirmed on ground |
| `takeoff` | `{"altitude_m":5.0}` | Armed, on ground, GUIDED and launch-ready |
| `land` | `{}` | Armed and airborne or taking off |
| `return_to_launch` | `{}` | Armed and airborne, with healthy position and valid home; not LAND mode |

The [profile](../config/navigation.sitl.toml) sets takeoff bounds 1–10 m, minimum launch battery 20%, dynamic-update age 3 s, dispatch interval 1 s and acknowledgment deadline 10 s. Landing and disarming do not require launch-only battery/GPS checks. RTL uses the autopilot's own return settings; the takeoff ceiling does not bound RTL altitude.

An `accepted` outcome acknowledges the command; it does not establish flight completion. Observe `flight_state` and position separately before interpreting progress. Never automatically retry `outcome_unknown`: native work may have executed and can continue after cancellation/timeout. Uncertain outcomes, post-control link changes and unexpected armed mode changes require independent operator reconciliation and server restart. The [navigation runbook](../docs/runbooks/navigation.md) specifies all required messages, validation rules, error fields and recovery limits.

## 6. Run automated acceptance

From the MAMBA checkout, install the simulation group and choose a **new output directory for every run**:

```bash
cd ~/projects/MAMBA
uv sync --locked --group simulation
```

These harnesses start their own native simulator and, where applicable, their own MCP subprocess. They use isolated EEPROM and dynamic loopback ports, leaving an operator's existing simulator and client configuration alone. Keep the selected instance unused and run instance-32 scenarios sequentially. They do not need the manual MAVProxy route from steps 2–3.

### Read-only data and recovery — instance 31

```bash
uv run --locked --group simulation python tests/simulation/validate_read_only.py \
  --ardupilot "$HOME/ardupilot" --output /tmp/mamba-read-only-NEW
```

This stationary/disarmed harness checks the four-tool catalog and the original five telemetry categories, compares SDK readings with independent MAVLink frames, and exercises missing topics, partial/total failures, cancellation and disconnect/recovery. It does not arm, move or write vehicle parameters. See the [recorded results and comparison tolerances](../docs/testing/mamba-26-27-sitl.md). The added `flight_state` category has automated unit/MCP coverage and separate flight acceptance below.

### Basic flight — instance 32

```bash
uv run --locked --group simulation python tests/simulation/validate_navigation.py \
  --ardupilot "$HOME/ardupilot" --output /tmp/mamba-navigation-NEW
```

The harness uses the checked-in navigation profile, selects GUIDED, discovers the firmware's RTL parameter names and confirms simulator-only settings for a 5 m return altitude, zero final altitude, minimum climb and loiter. Arming checks remain enabled. It then tests arm/disarm, 5 m takeoff/land, a second takeoff/RTL sortie, rejection of unarmed takeoff and mid-air disarm without matching command frames, final `ping` and cleanup. Flight state is compared with independent wire observations; takeoff tolerance is 0.5 m.

The [2026-11-30 acceptance record](../docs/testing/mamba-3-sitl.md) passed with all five actions, nine-tool discovery and simulator exit code 0. RTL began near home; this does not validate long-distance return, flight fault recovery or hardware operation.

### MAVLink-M compatibility — instance 32

```bash
uv run --locked --group simulation python tests/simulation/validate_mavlink_m.py \
  --ardupilot "$HOME/ardupilot" --output /tmp/mamba-mavlink-m-NEW
```

This stationary/disarmed experiment loads the pinned XML and validates `PARTICIPANT_POSITION` encoding/decoding with an independent peer. It does not add MCP tools or production publishing. See the [compatibility runbook](../docs/runbooks/mavlink-m.md) and [retained evidence](../docs/testing/mamba-28-29-sitl.md).

## Results, troubleshooting and cleanup

A passing harness exits with code `0` and reports `"passed": true`. Read-only and navigation outputs include `report.json`, `wire-observations.jsonl`, `sitl.log` and `mcp-*.log`; the MAVLink-M output includes its generated decoder/schema assets. The navigation report retains source and binary hashes, profile, parameter echoes, MCP results, independent states and timings. Preserve reports with the actual MAMBA and ArduPilot revisions; temporary output directories may be cleared by the host.

| Symptom | Check |
| --- | --- |
| Four tools when actions are expected | Add `--navigation-config` with the absolute profile path and restart the client-managed server |
| `navigation_disabled` | Check the profile schema and literal loopback transport; the wildcard vehicle example is not eligible |
| `ping` works but status is `unconfigured` | Add `--config` with the correct absolute vehicle TOML path and restart |
| Discovery timeout | Check actual heartbeat delivery, routing, port and expected system ID |
| Port/instance already in use | Stop only a duplicate process you own, or choose a free setup; instances 31/32 must be available for their harnesses |
| Telemetry timeout or missing command evidence | Verify GCS stream/home/estimator messages and allow initialization; inspect the specific category or state error |
| `invalid_state` or `unhealthy` | Check actual armed/landed/mode state and the required health/battery/position evidence; do not bypass guards |
| `busy` or `rate_limited` | Native work is pending or the dispatch interval has not elapsed; do not queue conflicting calls |
| `outcome_unknown` or `navigation_blocked` | Inspect and reconcile SITL through an independent operator path before deliberate restart; do not automatically retry |
| Unexpected firmware Git hash formatting | SDK-derived strings are passed through; see the [known issue](../docs/testing/mamba-26-27-sitl.md#limits-and-open-observations) |

The harnesses terminate their owned processes on exit. After a manual check, remove only the MAVProxy outputs you added and stop SITL if you started it for that check. To run unit and stdio integration tests independently:

```bash
uv run --locked pytest -q
git diff --check
```

The [latest recorded suite](../docs/development.md#mamba-3--f3-navigation-validation--2026-11-30) passed 222 tests. The simulation evidence does not establish complete F7 safety, per-operation human authorization, comprehensive manual override, Gazebo/payload integration or hardware readiness.
