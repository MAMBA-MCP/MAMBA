# Feature Acceptance Matrix

Source: proposal §9, except F19 (release table only). IDs follow the appendix; see [numbering reconciliation](../requirements.md). These are summarized acceptance scenarios, not executable tests or exhaustive replacements for the proposal. F1 has automated stdio coverage. F2 (MAMBA-2, MAVSDK Drone Connection) has discovery/status implemented with unit and stdio integration evidence; ArduPilot SITL acceptance remains pending. MAMBA-26/27 implement read-only information and telemetry under F2 and partial F3, with automated coverage and a passed single-vehicle [WSL SITL scenario](mamba-26-27-sitl.md). Broader F2/F3 acceptance remains pending. Other rows are **not run / not implemented**. The level allocation and scenario IDs below are organizational recommendations. Evidence requirements are defined in the [testing plan](README.md).

| Feature | Scenario ID / planned levels | Acceptance focus |
| --- | --- | --- |
| F1 — MCP foundation | A01; integration | Start server, connect client, discover/invoke test tool; invalid requests and tool failures remain controlled; reconnect without server restart |
| F2 — Vehicle connection | A02; integration, simulation | Discover and retain vehicle connection, expose status, detect disconnect without server failure; handle timeout, bad URI, and multiple systems |
| F3 — Basic tools | A03; unit, integration, simulation | Read-only health/position/altitude/velocity/battery/GPS retrieval is implemented (MAMBA-27; see [vehicle data](../runbooks/vehicle-data.md)); optional guarded SITL navigation is implemented (MAMBA-3; see [navigation](../runbooks/navigation.md)). Hardware navigation and full safety remain unaccepted. Return health/position/altitude/battery; permitted arm/disarm/takeoff/land/return-to-launch; invalid parameters, unavailable telemetry and SDK failures return useful structured errors |
| F4 — Audit trail | A04; integration | Successful, rejected and failed calls have chronological timestamps, appropriate arguments, responses and outcomes sufficient to reconstruct sequence; detect logging failures |
| F5 — Simulation pipeline | A05; simulation | Start Gazebo/SITL, connect through MAVSDK/MAMBA, obtain telemetry and execute basic simulated commands; reproducible restart; controlled startup/port/termination failures |
| F6 — Initial testing | A06; simulation | Agent discovers/selects basic tools, obtains telemetry and executes valid navigation; invalid requests/arguments, unhealthy state, disconnect and SDK failures handled |
| F7 — UAV state machine | A07; unit, integration, simulation | State reflects telemetry; valid transitions permitted; invalid/unknown/stale/inconsistent-state operations rejected before MAVSDK with logged explanations |
| F8 — Advanced navigation | A08; integration, simulation | Discover/select advanced tools, execute a valid multi-action mission, observe progress; reject/report invalid or interrupted mission operations |
| F9 — Sequencing/timing | A09; unit, simulation | Valid sequences succeed; conflicting concurrent commands, excessive call rate, premature transitions and timeouts produce deterministic enforcement and structured feedback |
| F10 — Operator interface | A10; integration, simulation | Submit natural-language intent, show agent response, connection status, telemetry and notifications; clearly present backend/agent/vehicle failures |
| F11 — Authorization | A11; unit, integration, simulation | Protected operation waits for operator; denial prevents execution; approval permits only intended action; expiry, reuse, changed parameters, unauthorized approval or pending communication loss do not execute protected operation; log activity |
| F12 — MAVLink-M stubs | A12; unit, integration | Document/test abstraction and supported message representation against harness; encoding/decoding/dialect/component/response errors controlled; clearly identify stub limitations |
| F13 — Manual override | A13; unit, integration, simulation | Override takes precedence; cancel/safely suspend pending agent commands, reject new state changes, permit manual control, show/log status; no automatic agent takeover |
| F14 — Payload simulation | A14; integration, simulation | Initialize representative payload, send supported MAVLink-M operation, return status; unsupported/unavailable/delayed/fault cases controlled; document simulation limits |
| F15 — Payload state machines | A15; unit, simulation | Valid operation succeeds; invalid transition, vehicle-state conflict, missing authorization, unknown/stale/disconnected payload rejected before transmission; log transitions/reasons |
| F16 — Safety benchmark | A16; simulation | Repeat valid and invalid state, concurrency, rate, authorization, stale telemetry, disconnect, payload-failure and manual-override scenarios; collect decisions/reasons, latency, sequence/transition correctness and agent response; required safety tests pass |
| F17 — Hardware pipeline | A17; hardware after simulation | Follow approved pre-test procedure, identify physical vehicle, verify telemetry-only path, then approved low-risk action; retain safety enforcement, manual override and audit evidence |
| F18 — USV/UGV states | A18; unit, integration, simulation or approved test interface | Select correct UAV/USV/UGV state model; valid class-specific actions succeed; incompatible tools/transitions rejected; shared infrastructure works without UAV-only assumptions |
| F19 — Hardware testing | A19; hardware, criteria TBD | No detailed appendix acceptance section; define scope, prerequisites, scenarios and evidence with stakeholders before claiming coverage or completion |
| F20 — Multi-UAS | A20; integration, simulation | Two SITL vehicles have unique identities and independent telemetry/state; route commands correctly, retrieve individual/combined information, reject invalid identifiers, isolate disconnects and simultaneous requests |

## Completion record

When executable scenarios exist, link each scenario ID to its test/scenario artifact and record run evidence, pass/fail, exceptions, and reviewer. F1/F2 automated evidence: `uv run --locked pytest -q`, including `tests/unit/test_vehicle_connection.py` and `tests/integration/test_stdio.py`. Coverage includes identity selection, timeout, disconnect/recovery, SDK failure, persistent transport, cleanup, and stdio status/ping. Real native SDK evidence covers empty-endpoint startup/timeout only; vehicle discovery/disconnect acceptance requires the pending [SITL sequence](../runbooks/connection.md). Other rows remain planning coverage only.

MAMBA-26/27 automated record (2026-11-03): `uv run --locked pytest -q` passed 58 tests. Added artifacts: `tests/unit/test_vehicle_data.py`, `tests/integration/test_vehicle_tools.py`, and extended stdio discovery/error tests. F2 information and F3 telemetry remain pending telemetry-only SITL comparison, disconnect/recovery, and cleanup acceptance described in the [vehicle data runbook](../runbooks/vehicle-data.md). F3 navigation and safety acceptance remain planned.

Consolidated telemetry record (2026-11-03): `uv run --locked pytest -q` passed 76 tests. `tests/unit/test_telemetry_batch.py` adds selected-field validation, parallel collection, partial/total failures, a shared deadline, batch cancellation/shutdown cleanup, and whole-batch session invalidation. MCP integration now covers the four-tool catalog and migration away from the five telemetry names. This updates the read-only portion of F3 / MAMBA-27; navigation and SITL/hardware acceptance remain pending.

MAMBA-26/27 WSL SITL record (2026-11-03): the
[opt-in executable scenario](../../tests/simulation/validate_read_only.py)
and [retained evidence](evidence/mamba-26-27-wsl.json) establish read-only
information/telemetry retrieval, independent wire comparisons, missing-topic
errors, cancellation, disconnect invalidation, responsiveness and recovery
for one stationary disarmed ArduCopter. See the [scope and limits](mamba-26-27-sitl.md).
This closes that telemetry-only validation gap; it does not accept all of F2/F3,
multi-system routing, navigation, safety enforcement, or hardware operation.

MAMBA-28/29/30 record (2026-11-03): native custom XML loading and the
`PARTICIPANT_POSITION` semantic helper have passed isolated SITL-derived,
two-way loopback wire acceptance. The [scenario](../../tests/simulation/validate_mavlink_m.py),
[retained evidence](evidence/mamba-28-29-wsl.json), and
[mapping matrix](../mavlink-m-mappings.md) distinguish loader support from
unimplemented mappings. This is partial F2/F12 evidence, not full F12/F14,
payload, safety or hardware acceptance. No additional MCP tools are exposed.


MAMBA-3 / F3 navigation record (2026-11-30): 222 automated tests passed.
Optional five-action discovery, profile/parameter/state/source/freshness
rejections, conflict/rate rules, native timeout/cancellation/cleanup and typed
MCP error results are covered. A separate real stdio flight harness passed
arm/disarm, 5 m takeoff and land, and a second takeoff/RTL sequence on owned
quad SITL. Unarmed takeoff and mid-air disarm were rejected with no matching
flight-command frames; final ping and cleanup passed. See
[retained MAMBA-3 evidence](mamba-3-sitl.md). MAMBA-31/33/34/35/36 have this
simulation implementation/evidence; MAMBA-32 reuses existing telemetry, extended
with flight-state observation. This does not establish full F6 agent behavior,
F7/F9 safety/sequencing, F11 authorization, F13 override or hardware acceptance.
