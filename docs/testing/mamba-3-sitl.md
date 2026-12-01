# MAMBA-3 / F3 navigation SITL acceptance

The opt-in flight harness passed on 2026-11-30 using a newly launched native
ArduCopter quad simulator and real stdio MCP. The retained record is
[evidence/mamba-3-navigation-wsl.json](evidence/mamba-3-navigation-wsl.json).
It includes actual MCP results, schemas/annotations, independent wire states,
RTL parameter echoes, timings, exit status and SHA-256 hashes of runtime source,
harness, profile, manifest and lockfile. The working implementation was
uncommitted on base `77dfde61e12616c3cae35900b09eafaa54e45a6b`; the source
hashes identify the exercised files rather than claiming the base has navigation.

## Environment and reproduction

WSL2, Python 3.14.4, FastMCP 2.14.7, native MAVSDK 4.0.6, MCP 1.30.0 and
pymavlink 2.4.49 were used. ArduPilot source revision was
`32f57526823a4e3e0155750ba69f8173c7e1dff7`. Exact binary/default parameter
hashes are retained because a checkout alone does not prove build provenance.

```bash
uv sync --locked --group simulation
uv run --locked --group simulation python tests/simulation/validate_navigation.py \
  --ardupilot /home/m276186/ardupilot --output /tmp/mamba-navigation-final
```

For reproduction use the actual ArduPilot path and a **new output directory**.
The harness owns instance 32, isolated EEPROM, quad physics at home
40 degrees N / 74 degrees W / 125 m AMSL, dynamic loopback ports and a stdio
MCP subprocess. Keep instance 32 unused. It never attaches to an existing or
physical vehicle. No Gazebo or graphical GCS is required.

The GCS side requests telemetry/home/extended/estimator updates, selects GUIDED
while disarmed, and sets/reads back `RTL_ALT_M=5`, `RTL_ALT_FINAL_M=0`,
`RTL_CLIMB_MIN_M=0`, `RTL_LOIT_TIME=0` in disposable simulator state. Pre-arm
checks remain enabled. A legacy centimetre fallback exists but was not exercised
by this firmware. MAMBA tools do not expose these mode/parameter setup operations.

## Observed results

Run: `2026-11-30T12:50:12.885307+00:00` to
`2026-11-30T12:51:53.533563+00:00`; 11,230 independent incoming frames recorded.

| Check | Result |
| --- | --- |
| Catalog | Nine tools; action annotations and typed schemas present |
| Initial telemetry | Health, position, battery and flight-state available |
| Unarmed takeoff | Structured `invalid_state`, MCP error flag, no corresponding flight-command frame |
| Arm/disarm | Acknowledged; independent heartbeat/landed-state confirmed both transitions |
| Takeoff | 5 m acknowledged; independent altitude reached 5 ± 0.5 m while armed/airborne in 4.958 s |
| Flight telemetry | Position/battery/flight-state returned without category errors; armed and in-air true |
| Mid-air disarm | Structured `invalid_state`; no arm/disarm command frame |
| Land | Acknowledged, then independently ground/disarmed in 12.709 s |
| Second sortie and RTL | Another 5 m takeoff, RTL mode, then ground/disarmed in 15.776 s after RTL acknowledgment |
| Final responsiveness | `ping` returned `pong` |
| Cleanup | MCP session exited; owned simulator exited with code 0 |

Accepted action calls took 0.009–0.023 s; acknowledgment and observed movement
completion are measured separately. Takeoff tolerance is 0.5 m. Rejection
checks inspect SDK-to-simulator command frames rather than only MCP prose.
RTL started near home, so no long-distance return performance is established.

Raw `report.json`, `mcp-navigation.log`, `sitl.log`, and
`wire-observations.jsonl` remain in `/tmp/mamba-navigation-final`. Temporary
files are not permanent storage; the retained JSON embeds the results and
independent observations used for these checks.

## Automated checks and limits

`uv run --locked pytest -q` passed **222 tests in 24.46 s**, with two upstream
Authlib deprecation warnings. Tests cover profiles, source/age/state guards,
heights, native failures/timeouts, conflicts/rates, staged cancellation,
reconnect, clock regression, unexpected modes, cleanup failure, cancellation
of shutdown, structured MCP errors and both catalogs. Package imports and
direct-script stdio are covered. uv/native checks ran with host approval
because of sandbox cache and native process/network restrictions. No manifest,
lockfile or packaging changes were needed.

This is narrow MAMBA-3 / F3 evidence, not full F7 safety or hardware readiness.
Other frames, wind, obstacles and long-distance RTL were not tested. SDK
denial/timeout, override and link-fault behavior is covered by substitutes,
not flight fault injection in this run. Force-arm, kill, missions, waypoints,
physical flight, production authorization and durable audit remain outside
the implementation. Source IDs/loopback are not authentication; receipt age is
not validated sensor measurement age. See the
[policy and operator recovery runbook](../runbooks/navigation.md).
