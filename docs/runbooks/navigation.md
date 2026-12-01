# Basic navigation — MAMBA-3 / F3

This opt-in implementation controls one ArduCopter SITL vehicle through native
MAVSDK v4 `ActionAsync`. It covers MAMBA-31 tool definitions, MAMBA-33 commands,
MAMBA-34 validation, MAMBA-35 errors and MAMBA-36 testing/documentation.
MAMBA-32 reuses the existing selected-field telemetry implementation.
Hardware operation, full F7 safety, F11 operator authorization, comprehensive
F13 manual override and durable F4 audit remain unimplemented.

## Enable an isolated simulator

The operator must ensure the endpoint belongs exclusively to SITL. Loopback
and `environment = "sitl"` do not authenticate a simulator or prevent a local
router bridging hardware. Never bridge a physical vehicle into this path.
An agent cannot enable commands by supplying approval or a telemetry reading.

Create a local vehicle file using the existing schema:

```toml
[vehicle]
connection_url = "udpin://127.0.0.1:14540"
system_id = 1
```

Configure the MCP client to launch:

```bash
uv run --locked python src/mamba/server.py \
  --config /absolute/path/to/vehicle.sitl.toml \
  --navigation-config config/navigation.sitl.toml
```

Use absolute paths in the client. The checked-in vehicle example binds
`0.0.0.0` and cannot enable navigation unchanged. Command connections require
literal loopback UDP/TCP; hostnames, wildcard listeners, remote endpoints and
serial are refused. Read-only connection formats remain supported normally.

Without `--navigation-config`, the catalog remains four tools. Supplying it
registers five more. An unreadable/invalid profile or ineligible transport
returns `navigation_disabled` from actions while read-only tools remain usable.
Restart after changing configuration.

The strict [profile](../../config/navigation.sitl.toml) requires every key:
`policy="arducopter_sitl_v1"`, `environment="sitl"`, takeoff bounds 1–10 m,
launch battery at least 20%, dynamic update age at most 3 s, dispatch interval
1 s and acknowledgment deadline 10 s. Unknown keys, invalid types, non-finite
values and inverted bounds are rejected. These are simulation defaults.

The operator/GCS must select GUIDED before arming and publish required state.
MAMBA observes passively; it does not change stream rates, disable pre-arm
checks, change RTL parameters, or offer generic mode/parameter/force-arm tools.

## Tools and results

| Tool | Arguments | Native operation | Required observed state |
| --- | --- | --- | --- |
| `arm` | `{}` | `arm()` | Disarmed, on ground, GUIDED, launch-ready and armable |
| `disarm` | `{}` | `disarm()` | Armed and confirmed on ground |
| `takeoff` | `{"altitude_m":5.0}` | `set_takeoff_altitude()`, then `takeoff()` | Armed, on ground, GUIDED and launch-ready |
| `land` | `{}` | `land()` | Armed and airborne or taking off |
| `return_to_launch` | `{}` | `return_to_launch()` | Armed and airborne, healthy position and valid home; not LAND mode |

Takeoff height is metres above launch ground within the profile. Strings,
booleans, missing/non-finite/out-of-range heights are rejected. No action
accepts a vehicle selector. Annotations are `readOnlyHint=false`,
`destructiveHint=true`, `idempotentHint=false`, `openWorldHint=true`.

Domain results contain `command_id`, `system_id`, `action`, UTC `reported_at`,
`outcome`, nullable `sdk_result` and nullable `error` (`code`, `message`). Text
JSON and MCP `structuredContent` match. Framework input-schema errors occur
before the handler and retain ordinary MCP error formatting.

| Outcome | Meaning | MCP `isError` |
| --- | --- | --- |
| `accepted` | Native SDK returned success/acknowledgment | false |
| `rejected` | Validation or definitive SDK denial prevented acceptance | true |
| `failed` | Definitive SDK failure or pre-submission service failure | true |
| `outcome_unknown` | Submitted work may have executed despite timeout, cancellation, loss or indeterminate failure | true |

Acknowledgment is not flight completion. Request
`get_vehicle_telemetry(fields=["flight_state","position"])` to observe progress.
`flight_state` includes SDK `armed`, `in_air`, `landed_state`, `flight_mode`;
enums retain their SDK names. Four concurrent readings form a non-atomic
category; `received_at` is assembly/receipt time, not sensor age or permission
to act. See [MAVSDK action/state handling](https://mavsdk.mavlink.io/v4/en/cpp/guide/general_usage.html).
RTL uses autopilot home and RTL settings. Takeoff limits do not cap its climb
altitude or guarantee it lands.

## Deterministic command evidence

`safety.py` owns profile validation and the versioned transition policy;
`navigation.py` owns private evidence, actions and native lifetime. No earlier
MCP telemetry response authorizes a command. Native MavlinkDirect callbacks are
stamped with monotonic time before event-loop scheduling, filtered to the
configured system and autopilot component 1, and bound to connection generation.
The policy requires ArduPilot and a recognized multicopter; quad SITL is the
acceptance target, with other frames unvalidated.

Every action requires fresh `HEARTBEAT` and `EXTENDED_SYS_STATE`. Unknown landed
state or disarmed/airborne contradiction is rejected. Launch requires fresh
`SYS_STATUS`: gyro, accelerometer, compass and GPS must be present, enabled and
healthy, with sufficient known battery. Arm also requires the pre-arm-check
bit; takeoff omits that disarmed-only requirement. Launch and RTL require fresh
`GPS_RAW_INT` with 3D-or-better fix, range-valid `GLOBAL_POSITION_INT`, and
`EKF_STATUS_REPORT` with attitude, horizontal/vertical velocity and absolute
horizontal/vertical position flags, without constant-position mode. Valid
`HOME_POSITION` must have arrived in this generation; it is static evidence
within that generation. Launch/RTL require standby/active autopilot status.
Land/disarm do not require launch health, battery, GPS or estimator evidence.

Duplicate position boot timestamps do not refresh age. A backwards clock
invalidates evidence and blocks navigation, conservatively including reordered
position packets; reboot recovery and 32-bit clock wrap are not implemented.
Callback receipt does not authenticate source identity or prove sensor age.
These simulation checks do not establish full S1 or F7 acceptance.

One native action operation may run at a time. Conflicts return `busy` rather
than queue; excessive dispatch returns `rate_limited`. Each takeoff stage
revalidates the target, generation, evidence and request. Acknowledgments do
not optimistically change observed state.

## Uncertain outcomes and operator recovery

Executor-based native work cannot be forcibly cancelled. Caller timeout or
cancellation does not release its operation or SDK handles. No subsequent
takeoff stage runs after altitude setup is abandoned. MAMBA does not automatically issue another SDK action call. Pending work remains
tracked and keeps the vehicle busy. Shutdown drains it before plugin/SDK
destruction, including cancellation during cleanup, so shutdown can exceed
the caller deadline if native work stalls.

SDK timeout or post-submission connection loss produces `outcome_unknown`.
Uncertain outcomes, post-control connection changes, and unexpected armed mode
changes block further commands until reconciliation and deliberate restart.
Expected GUIDED → LAND/RTL changes are accounted for. Mode checks cannot detect
all manual takeovers, particularly ones preserving mode; this is not full F13.

Never automatically retry uncertain work. Inspect SITL with an independent GCS,
establish actual state and recover through the operator path before restarting
the MCP subprocess. Read-only tools remain independent.

Controlled codes include `navigation_disabled`, `not_connected`,
`invalid_target`, `connection_changed`, `missing_state`, `unknown_state`,
`stale_state`, `inconsistent_state`, `unhealthy`, `invalid_parameters`,
`invalid_state`, `busy`, `rate_limited`, `navigation_blocked`, `timeout`,
`sdk_rejected`, `sdk_failed`, `outcome_unknown`. SDK enum names remain visible.
Stderr diagnostics record IDs, parameters, update evidence, decisions, native
outcomes and elapsed time. No application log file or durable audit exists.

## Validate on an owned local SITL process

Automated substitutes exercise profiles, transitions, source/age checks,
transmission rejection, concurrency/rate, SDK errors, staged cancellation,
generation changes, late completion, MCP errors and teardown. Stdio checks
cover both catalogs and configuration errors.

```bash
uv sync --locked --group simulation
uv run --locked --group simulation python tests/simulation/validate_navigation.py \
  --ardupilot /absolute/path/to/ardupilot --output /tmp/mamba-navigation-NEW
```

The output directory must not exist. The harness launches its own quad SITL
instance 32, isolated EEPROM and dynamic loopback ports, plus a real stdio MCP
process. Keep instance 32 unused. Port release/rebind has a collision window;
collisions fail rather than pass acceptance. GCS setup discovers metre or
legacy centimetre RTL parameter names, sets 5 m minimum return altitude and
zero final altitude/minimum climb/loiter, then checks echoes. Arming checks
remain enabled. This setup never targets an existing or physical vehicle.

The sequence covers arm/disarm, 5 m takeoff/land, a separate RTL sortie and
wire-verified rejection of unarmed takeoff/mid-air disarm. Takeoff comparison
tolerance is 0.5 m. RTL starts near home and does not test a long-distance return.
The harness writes `report.json` even on failure, `mcp-navigation.log`,
`sitl.log`, `wire-observations.jsonl`, and terminates its owned simulator in
cleanup. Retain revisions, binary/default hashes, profile, parameter echoes,
MCP results, independent state, timings and exit status. See the
[navigation acceptance record](../testing/mamba-3-sitl.md).
