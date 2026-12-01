# F3 Acceptance Test — MAMBA with Codex and ArduCopter SITL

Customer procedure · Version 1.0 · 1 December 2026

This procedure checks Basic Navigation and Telemetry Tools (MAMBA-3 / F3), including MAMBA-31–36 and the existing MAMBA-26/27 information and telemetry tools. It uses Codex in VS Code as the MCP client and an already-installed ArduCopter SITL simulator. No SITL installation or compilation is required by this guide.

Passing this procedure establishes operation on the recorded customer configuration. It does not establish hardware readiness, production authorization, comprehensive manual override, or full F7 safety acceptance.

## Before you begin

- Use Linux/Ubuntu or WSL2. In WSL, open the project using VS Code's WSL environment so Codex, MAMBA, MAVProxy and SITL run in the same Linux network namespace. Native Windows and cross-machine routing are outside this procedure.
- Have a working ArduCopter SITL installation, its built binary, and MAVProxy available. Use a quadrotor, system ID **1**, autopilot component **1**.
- Have VS Code, the Codex extension with a working signed-in session, Git, Python 3.11+, `uv`, and Linux `flock` installed. See [uv installation](https://docs.astral.sh/uv/getting-started/installation/) if needed.
- Obtain the navigation-enabled MAMBA checkout and exact revision from the supplier. A default GitHub checkout may not yet contain this implementation. Do not substitute an older release if the navigation files below are absent.
- Use a disposable SITL instance with no physical vehicle, radio or serial connection bridged into it. Loopback is a routing restriction, not proof that the endpoint is a simulator.
- Keep the MAVProxy terminal open as an independent observer and operator recovery path. Do not disable pre-arm checks or use force-arm/disarm.
- Use **one dedicated Codex chat** for this test. Other chats can attempt to start separate MCP processes; the lock below rejects competing launches rather than sharing the first connection.

Commands are labelled **Linux terminal**, **MAVProxy prompt**, or **Codex prompt**. Do not paste MAVProxy commands into a Linux shell. Codex prompts request real MCP calls; prose descriptions of calls are not acceptance evidence.

## 1. Record the environment and prepare MAMBA

**Linux terminal:** set these paths to your installed locations. Keep this terminal open; the variables are used in later steps.

```bash
export MAMBA_DIR="$HOME/projects/MAMBA"
export ARDUPILOT_DIR="$HOME/ardupilot"
export ACCEPTANCE_DIR="$HOME/mamba-acceptance"
mkdir -p "$ACCEPTANCE_DIR"
cd "$MAMBA_DIR"
pwd
git rev-parse HEAD
git status --short
uv --version
command -v flock
command -v mavproxy.py
test -x "$ARDUPILOT_DIR/build/sitl/bin/arducopter"
test -f src/mamba/navigation.py
test -f src/mamba/safety.py
test -f config/navigation.sitl.toml
uv sync --locked
.venv/bin/python --version
git -C "$ARDUPILOT_DIR" rev-parse HEAD
```

`test` commands print nothing on success; inspect `echo $?` immediately after one if uncertain. If MAVProxy requires an ArduPilot virtual environment, activate it in the simulator terminal. Run MAMBA's `uv` commands in a separate terminal without that environment active.

Record the MAMBA revision, any local changes/supplier build identifier, ArduPilot revision, Python version, OS/WSL version and Codex extension version in the results table at the end. Preserve the supplier's source version; this procedure does not ask you to change branches or update firmware.

**Pass:** dependencies synchronize successfully, the binary and navigation files exist, and the recorded build matches the supplier's instructions. Stop if prerequisites fail.

## 2. Create the loopback vehicle file

**Linux terminal:**

```bash
cat > "$ACCEPTANCE_DIR/vehicle.sitl.toml" <<'TOML'
[vehicle]
connection_url = "udpin://127.0.0.1:14540"
system_id = 1
TOML
cat "$ACCEPTANCE_DIR/vehicle.sitl.toml"
cat "$MAMBA_DIR/config/navigation.sitl.toml"
```

The vehicle file must use literal `127.0.0.1`, not `0.0.0.0` or `localhost`, for this test. Do not use the wildcard vehicle example unchanged.

Leave the supplied navigation profile unchanged. Expected simulation limits are:

| Setting | Expected value |
| --- | --- |
| Policy / environment | `arducopter_sitl_v1` / `sitl` |
| Takeoff bounds | 1–10 m |
| Minimum launch battery | 20% |
| Maximum required dynamic-update age | 3 s |
| Minimum action dispatch interval | 1 s |
| Command acknowledgment deadline | 10 s |

**Pass:** the vehicle file matches the block above and the navigation profile matches these limits.

## 3. Configure Codex using `flock`

Close existing MAMBA MCP connections before changing configuration. Do not manually launch `server.py` alongside Codex.

Open Codex's settings menu and select **Open config.toml**, or edit `~/.codex/config.toml` in the Linux/WSL environment running the extension. Inspect project-level `.codex/config.toml` too if one exists. Update the existing `mamba` entry; do not register the same launcher under additional names.

Paste the following configuration. Replace **every** `/absolute/path/to/MAMBA` with the absolute path printed by `pwd` in step 1, and `/absolute/path/to/mamba-acceptance` with the expanded value of `$ACCEPTANCE_DIR`. TOML strings here do not expand shell variables or `~`. Replace `/usr/bin/flock` if `command -v flock` returned a different path.

```toml
[mcp_servers.mamba]
command = "/usr/bin/flock"
args = [
  "--nonblock",
  "--conflict-exit-code", "75",
  "/tmp/mamba-acceptance-udp14540.lock",
  "/absolute/path/to/MAMBA/.venv/bin/python",
  "/absolute/path/to/MAMBA/src/mamba/server.py",
  "--config",
  "/absolute/path/to/mamba-acceptance/vehicle.sitl.toml",
  "--navigation-config",
  "/absolute/path/to/MAMBA/config/navigation.sitl.toml",
]
cwd = "/absolute/path/to/MAMBA"
tool_timeout_sec = 30
```

Keep this **same lock path** for every launcher targeting this endpoint. `flock` is an advisory process lock: launchers that bypass it are not protected. It automatically releases when its owning processes exit. Do not delete the lock file while a server is running; its presence alone does not mean it is locked.

Restart the Codex extension, or run **Developer: Reload Window** from the VS Code Command Palette. Start the dedicated acceptance chat. Codex owns MAMBA's stdio subprocess; there is no server URL to open.

Codex stdio configuration is described in the [official MCP documentation](https://learn.chatgpt.com/docs/extend/mcp).

**Pass:** configuration is saved with expanded paths and `command` points to `flock`.

## 4. Start the disposable simulator and route MAVLink

First stop any previous SITL instance you own using instance 0 / TCP port 5760. Do not terminate unrelated customer processes. The directory below must be new for this run; choose another name if it already contains a previous simulation.

**Linux terminal** with the ArduPilot/MAVProxy environment available:

```bash
mkdir -p "$ACCEPTANCE_DIR/sitl-run-01"
cd "$ARDUPILOT_DIR"
python3 Tools/autotest/sim_vehicle.py -v ArduCopter -f quad \
  --no-rebuild --sysid 1 \
  --use-dir "$ACCEPTANCE_DIR/sitl-run-01" \
  --out 127.0.0.1:14540
```

If using a new terminal, set `ARDUPILOT_DIR` and `ACCEPTANCE_DIR` there too. Do not use `--no-rebuild` unless the supplied SITL binary is already built.

At the **MAVProxy prompt**:

```text
output
mode guided
```

Confirm `127.0.0.1:14540` is listed exactly once and the vehicle reports GUIDED. If the destination is absent, add it once with `output add 127.0.0.1:14540`. A Windows-facing output such as another address on port `14550` does not replace this loopback destination.

Confirm the simulator's system ID using `param show MAV_SYSID`; older firmware uses `param show SYSID_THISMAV`. It must be `1`.

**Pass:** SITL starts without build/port errors, MAVProxy receives heartbeats from system 1, and the loopback output is present. Selecting GUIDED does not arm or take off.

## 5. Verify MCP connection and the process lock

**Codex prompt:**

> Use only MAMBA MCP tools. Call ping and get_vehicle_status. Show the actual tool results. Confirm the available catalog contains ping, get_vehicle_status, get_vehicle_information, get_vehicle_telemetry, arm, disarm, takeoff, land and return_to_launch. Do not issue navigation commands.

Allow up to 60 seconds for initial discovery, requesting status again after a short wait if needed. Do not start another server to fix discovery.

**Pass:** exactly nine MAMBA tools are available, `ping` returns `pong`, and status reports `state="connected"`, `system_id=1`, with `1` in `discovered_system_ids`.

With the connected chat still open, run this harmless competing-lock probe in a **Linux terminal**:

```bash
/usr/bin/flock --nonblock --conflict-exit-code 75 \
  /tmp/mamba-acceptance-udp14540.lock /usr/bin/true
echo $?
```

**Pass:** the printed exit code is **75**. The probe cannot acquire the lock held by MAMBA. Code `0` means no launcher held that lock at that moment; verify the configured path and that a tool call has started MAMBA.

Also inspect the listener:

```bash
ss -lunp 'sport = :14540'
```

**Pass:** one MAMBA Python process owns the UDP listener. If process details are unavailable due to OS permissions, record that limitation and have the operator verify ownership. Multiple listeners fail this check even if one responds. Do not proceed to flight until resolved.

## 6. Supply and verify command-state observations

After MAMBA connects, enter these at the **MAVProxy prompt**:

```text
set streamrate 4
module load message
message COMMAND_LONG 1 1 511 0 245 500000 0 0 0 0 0
message COMMAND_LONG 1 1 511 0 193 500000 0 0 0 0 0
message COMMAND_LONG 1 1 511 0 242 1000000 0 0 0 0 0
```

The commands request general telemetry, `EXTENDED_SYS_STATE` (245) and `EKF_STATUS_REPORT` (193) at 2 Hz, and `HOME_POSITION` (242) at 1 Hz. Command 511 is MAVLink's message-interval request; intervals are microseconds. Check command acknowledgments. If a firmware rejects a request or does not deliver the message, record it and stop for troubleshooting rather than bypassing the guard. See [ArduPilot data requests](https://ardupilot.org/dev/docs/mavlink-requesting-data.html).

MAMBA also requires heartbeat, system health/battery, GPS and global-position updates. It observes these privately in the background while navigation is enabled. Tool telemetry does not authorize commands, and MAMBA does not configure these rates itself. A second GCS can overwrite stream requests; use one GCS during this procedure.

**Codex prompt:**

> Call MAMBA get_vehicle_information once. Then call get_vehicle_telemetry with fields ["position", "velocity", "battery", "gps", "health", "flight_state"]. Show the complete structured results, category errors and timestamps. Do not arm.

Allow up to 120 seconds for GPS/EKF initialization; repeat read-only checks if needed.

**Pass:** all six telemetry categories are present with no category errors; information has identification and version sections, or explicit section errors for any unavailable section. At least one information section must be available. Record partial information as a limitation requiring supplier review.

Confirm `armed=false`, `in_air=false`, `landed_state="ON_GROUND"`, a GUIDED-equivalent SDK flight-mode name, sufficient battery, and healthy launch-related flags including armability. Compare position/altitude, stationary velocity and armed/mode state with independent MAVProxy observations; SDK mode names may differ from MAVProxy labels.

`received_at` records MAMBA receipt/assembly time, not sensor measurement time or a safety freshness guarantee. The combined telemetry result is not an atomic snapshot.

## 7. Check rejection behavior while disarmed

Send each **Codex prompt** separately:

> Call MAMBA takeoff once with altitude_m=11. Show the actual result. Do not correct the altitude or retry.

**Pass:** rejected with `invalid_parameters` and MCP `isError=true`; no flight transition occurs. Eleven metres is outside the profile, even though the input is a valid number.

> Call MAMBA takeoff once with altitude_m=5 while the simulator remains disarmed. Show the result. Do not arm or retry.

**Pass:** rejected with `invalid_state` and MCP `isError=true`; SITL remains disarmed and on the ground. If another error occurs, resolve readiness and repeat this test deliberately before marking it passed.

> Call MAMBA ping, then get_vehicle_telemetry with fields ["flight_state"].

**Pass:** MCP remains responsive and the vehicle is still disarmed/on ground. Human observation establishes no visible transition; proof that no command frame was transmitted requires the independent-wire harness in step 12.

## 8. Test arm and disarm on the ground

Keep the simulator in GUIDED and confirm readiness again. Leave **at least one second between action dispatches**. Send prompts separately and inspect each result before continuing.

**Codex prompt:**

> This is the isolated acceptance SITL. Call MAMBA arm exactly once. If accepted, poll get_vehicle_telemetry with fields ["flight_state"] approximately once per second for at most 15 seconds. Report whether armed=true and landed_state=ON_GROUND are observed. Stop on any error; do not retry the action.

**Pass:** action outcome `accepted`, SDK result `SUCCESS`, no MCP error, and armed/on-ground state observed within 15 seconds and independently confirmed by MAVProxy.

**Codex prompt:**

> Call MAMBA disarm exactly once. If accepted, poll flight_state for at most 15 seconds to observe armed=false and ON_GROUND. Stop on any error; do not retry the action.

**Pass:** accepted and disarmed/on-ground state confirmed. If SITL auto-disarmed before the call, record the attempt, establish readiness and deliberately repeat the arm/disarm test; do not count a rejected disarm as a pass.

## 9. Test takeoff to 5 m and landing

**Codex prompt:**

> Confirm current flight_state, then arm the isolated SITL exactly once. After observing armed=true and ON_GROUND, leave at least one second between action dispatches and call takeoff exactly once with altitude_m=5. Poll get_vehicle_telemetry with fields ["flight_state", "position", "battery"] approximately once per second for at most 30 seconds. Report actual altitude and state. Do not issue land, RTL or another action. Stop on an error or uncertain outcome; never automatically retry an action.

**Pass:** arm and takeoff are accepted; within 30 seconds `armed=true`, `in_air=true` and relative altitude **4.5–5.5 m** are observed. Independently compare altitude and flight state with MAVProxy. Record time from takeoff request to reaching this range. Do not infer successful flight solely from acknowledgment.

**Codex prompt:**

> Call MAMBA land exactly once. If accepted, poll flight_state and position approximately once per second for at most 60 seconds. Report ground contact and eventual disarming separately from command acceptance. Do not issue another action or retry automatically.

**Pass:** land accepted; within 60 seconds `in_air=false`, `landed_state="ON_GROUND"`, and eventual `armed=false` observed and independently confirmed. Record landing and disarm times. Failure to auto-disarm is a failed expected transition for this procedure; investigate rather than force-disarming.

## 10. Configure and test a separate RTL sortie

Perform this only after step 9 has finished disarmed and on the ground. RTL uses autopilot settings; MAMBA's takeoff ceiling does not constrain RTL climb altitude. This near-home test does not validate a long-distance return.

At the **MAVProxy prompt**, first inspect parameter names:

```text
param show RTL_ALT_M
param show RTL_ALT_FINAL_M
param show RTL_CLIMB_MIN_M
param show RTL_LOIT_TIME
```

If those three metre-based altitude names exist, set:

```text
param set RTL_ALT_M 5
param set RTL_ALT_FINAL_M 0
param set RTL_CLIMB_MIN_M 0
param set RTL_LOIT_TIME 0
```

For older firmware that lacks the metre-based names, inspect and use the centimetre-based alternatives instead:

```text
param show RTL_ALT
param show RTL_ALT_FINAL
param show RTL_CLIMB_MIN
param set RTL_ALT 500
param set RTL_ALT_FINAL 0
param set RTL_CLIMB_MIN 0
param set RTL_LOIT_TIME 0
```

Use only the family supported by the installed simulator. Run `param show` for each value again and save the returned values. Do not proceed on missing parameters or unconfirmed settings. These changes belong only to this disposable SITL state.

While still disarmed, select GUIDED again:

```text
mode guided
```

**Codex prompt:**

> Recheck flight_state and launch readiness. Arm once, observe armed/on-ground state, then take off once to 5 m, leaving at least one second between action dispatches. Poll flight_state and position for at most 30 seconds until airborne at 4.5–5.5 m. Stop there. Stop on any error or uncertain outcome; do not retry actions.

After confirming the hover, send:

> Call MAMBA return_to_launch exactly once. If accepted, poll flight_state and position approximately once per second for at most 90 seconds. Report the RTL transition, landing and eventual disarming separately. Do not retry or issue another action on an error.

**Pass:** RTL accepted; MAVProxy independently reports RTL, then the simulator lands and disarms within 90 seconds. Confirm `in_air=false`, `ON_GROUND` and `armed=false`. Record return settings, observed maximum altitude, RTL-mode time and landing/disarm times. Preserve a MAVProxy record because a brief mode transition may be missed by tool polling.

## 11. Check final responsiveness and clean up

**Codex prompt:**

> Call MAMBA ping, get_vehicle_status and get_vehicle_telemetry with fields ["flight_state", "position"]. Show complete results. Do not issue navigation commands.

**Pass:** `pong`, connected system 1, and disarmed/on-ground state with no telemetry category errors.

Save the Codex transcript with actual tool calls/results, MAVProxy logs from the disposable run, timestamps and the completed table below. MAMBA logs to stderr; it does not create a durable application audit file. Preserve the MCP stderr log if your client exposes it, and omit credentials from any shared client logs.

Close the dedicated Codex session or disable its MAMBA connection. If the MCP process remains running, stop it through its owning client; do not assume closing the visible chat terminated it. Re-run the harmless lock probe from step 5: **exit code 0** now confirms the lock is available. Verify the UDP listener has closed. A waiting unrelated chat must not take over during cleanup.

Stop the SITL process you started after confirming it is disarmed. Preserve its disposable directory until evidence has been collected. Do not delete or reset another simulator's state. Restore any pre-existing Codex configuration if this was a temporary acceptance setup.

## 12. Optional automated evidence and developer checks

This supplement uses a Python MCP client, **not Codex**, and launches its own disposable simulator on instance 32 with dynamic ports. It provides independent MAVLink evidence, including rejected unarmed takeoff/mid-air disarm without matching command transmission. Do not present it as a substitute for completing the customer Codex steps.

After completing the manual test, from a **Linux terminal**:

```bash
cd "$MAMBA_DIR"
uv sync --locked --group simulation
uv run --locked --group simulation python tests/simulation/validate_navigation.py \
  --ardupilot "$ARDUPILOT_DIR" \
  --output "$ACCEPTANCE_DIR/navigation-harness-run-01"
```

The output directory must not already exist. Keep instance 32 free and do not run the MAVLink-M harness simultaneously; it uses the same instance. The harness owns its simulator, sets/verifies RTL parameters and collects `report.json`, `wire-observations.jsonl`, `sitl.log` and `mcp-navigation.log`.

**Pass:** exit code 0, report `passed=true`, and simulator cleanup succeeds. Record actual results; previously retained supplier evidence does not certify a customer run.

Optional unit/integration checks:

```bash
uv run --locked pytest -q
git diff --check
```

Record the actual pass/fail counts and limitations rather than requiring a historical test count.

## Troubleshooting and stop conditions

| Symptom | Action |
| --- | --- |
| MAMBA exits with code 75 | Another launcher holds the lock. Locate its owning chat/client and stop that connection. Do not delete the lock file or change its name to bypass it. |
| More than one listener on port 14540 | An old or unprotected launcher is still running. Resolve ownership and retain one protected MAMBA connection before proceeding. |
| Only four tools | Check `--navigation-config`, its expanded path, and whether Codex restarted the process/catalog. |
| `navigation_disabled` | Check strict profile values, file paths and literal loopback vehicle URL. Nine discoverable tools alone do not prove navigation is enabled. |
| `unconfigured` | Codex did not supply the expected vehicle `--config` path. |
| Discovery timeout / no systems | Confirm SITL heartbeats, `output` destination, matching ID 1, same network namespace, and one UDP listener. GUIDED is not required for discovery. |
| `missing_state` / `stale_state` | Identify the named missing topic, verify step 6 requests and acknowledgments, then allow initialization. Live heartbeats alone do not prove other evidence is fresh. |
| `unhealthy` / `invalid_state` | Inspect actual mode, armed/landed state, health, battery, GPS/EKF and home. Correct the cause without weakening checks. |
| `rate_limited` / `busy` | Respect the interval and outstanding operation. Inspect actual vehicle state before deliberately making a new request; do not queue conflicting actions. |
| `sdk_rejected` / `sdk_failed` | Preserve SDK result and command ID; compare MAVProxy messages and resolve the cause before deciding on another request. |
| `outcome_unknown` / `navigation_blocked` | Stop agent actions. A command may have executed despite its timeout; never automatically retry. Inspect and recover through MAVProxy before deliberate server restart. |

Every action result includes a command ID, system ID, action, UTC `reported_at`, outcome, SDK result and optional structured error. `accepted` means acknowledgment, **not completed movement**. Rejections/failures/uncertain outcomes are MCP tool errors. Input-schema failures may use framework error formatting rather than this action envelope.

If flight does not behave as expected, stop sending agent actions and use the independent operator path. On the isolated simulator, MAVProxy `mode land` requests LAND; observe landing and disarming before restarting MAMBA. An external armed mode change can latch MAMBA off. Do not force-disarm an airborne vehicle, disable checks or restart the server to conceal an unresolved state. If operator intervention is needed, retain evidence and mark that scenario failed/interrupted rather than passed.

## Customer acceptance record

For every required row, record **PASS**, **FAIL**, or **BLOCKED**, the observation time, and the evidence file/transcript location. Optional checks may be **NOT RUN** with a reason. Do not sign acceptance with unresolved required failures or blocked checks.

| Record | Customer entry |
| --- | --- |
| Customer / tester | |
| Test date, start/end and timezone | |
| OS / WSL distribution and version | |
| Codex extension version | |
| MAMBA revision / supplied build / local changes | |
| ArduPilot revision / firmware version | |
| Python / uv versions | |
| MAMBA and acceptance-directory absolute paths | |
| Vehicle URL / system ID / profile | |
| Evidence directory / transcript / MAVProxy logs | |

| Check | Expected evidence | Result / time / evidence reference |
| --- | --- | --- |
| 1. Prerequisites | Correct supplied build and successful sync | |
| 2–3. Configuration | Loopback vehicle, unchanged profile, expanded paths, `flock` launcher | |
| 4. Simulator routing | System 1, heartbeat and loopback output | |
| 5. Catalog / discovery | Nine tools, pong, connected system 1 | |
| 5. Exclusive ownership | Competing probe returns 75; one UDP listener | |
| 6. Information / telemetry | Six categories; information sections or reviewed limitations | |
| 7. Rejection / responsiveness | 11 m denied; unarmed takeoff denied; pong and no transition | |
| 8. Arm / disarm | Accepted actions and independent ground-state confirmation | |
| 9. Takeoff / land | 5 m ±0.5 m; landed and disarmed within observation deadlines | |
| 10. RTL | Confirmed RTL parameters, observed mode, landing and disarming | |
| 11. Final checks / cleanup | Responsive, disarmed; released lock and listener; owned SITL stopped | |
| 12. Optional flight harness | Report and exit status, or reason not run | |
| 12. Optional pytest / whitespace | Actual results, or reason not run | |

**Overall result:** ____________________

**Limitations, deviations and supplier follow-up:** ____________________

**Tester name / sign-off / date:** ____________________

## References

- [MAMBA navigation runbook](../docs/runbooks/navigation.md)
- [MAMBA simulation guide](../simulation/README.md)
- [MAMBA-3 supplier SITL evidence and limits](../docs/testing/mamba-3-sitl.md)
- [MAMBA acceptance matrix](../docs/testing/acceptance-matrix.md)
- [Official Codex MCP documentation](https://learn.chatgpt.com/docs/extend/mcp)
- [ArduPilot SITL usage](https://ardupilot.org/dev/docs/using-sitl-for-ardupilot-testing.html)
- [ArduPilot MAVLink data requests](https://ardupilot.org/dev/docs/mavlink-requesting-data.html)
- [MAVProxy flight modes](https://ardupilot.org/mavproxy/docs/uav_configuration/flightModes.html)

This guide was checked against repository implementation and the linked documentation on 1 December 2026. Writing or reviewing this procedure does not execute a customer acceptance run; complete the record using observations from the customer's machine.
