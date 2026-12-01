# Future Tests

The [manual SITL acceptance test](simulation/README.md) covers ArduPilot setup,
the Codex MCP harness, all four tools, and disconnect/recovery checks. It records
the observed four-tool smoke check separately from pending full acceptance.

Run `uv run --locked pytest -q`. `unit/test_vehicle_connection.py` covers F2/A02 using a controlled MAVSDK substitute; `integration/test_stdio.py` covers F1/A01 and F2/A02 through stdio and native empty-endpoint timeout. `unit/test_vehicle_data.py`, `unit/test_telemetry_batch.py`, and `integration/test_vehicle_tools.py` cover MAMBA-26/27 information/telemetry, typed MCP results, errors, session isolation, and cleanup. ArduPilot SITL and hardware acceptance remain pending. Test levels are [unit/](unit/), [integration/](integration/), [simulation/](simulation/), and [hardware/](hardware/). pytest is configured in `pyproject.toml`; coverage policy remains TBD.

Follow the [testing plan](../docs/testing/README.md), map future tests to [acceptance scenarios](../docs/testing/acceptance-matrix.md) and [safety rules](../docs/testing/safety-matrix.md), and document commands once implemented. Hardware tests must remain explicit, controlled procedures after applicable simulation validation; no hardware runner or automatic execution is established here.

MAMBA-3 tests add strict simulation profiles, transition/age/source rejection,
native action ownership, cancellation, uncertain outcomes, rate/concurrency,
MCP error flags and four/nine-tool catalogs. Flight-state retrieval remains
on demand and has separate cleanup/failure coverage. The opt-in
[`simulation/validate_navigation.py`](simulation/validate_navigation.py) launches
and owns isolated local ArduCopter SITL for flight acceptance; it is not run
by pytest and never uses an existing vehicle endpoint. See the
[navigation runbook](../docs/runbooks/navigation.md).

## Opt-in native SITL acceptance

`simulation/validate_read_only.py` launches an already-built ArduCopter binary,
connects a real stdio MCP client, compares telemetry with independent MAVLink
observations, and exercises stream loss, cancellation and reconnect. It is
deliberately outside default pytest collection. Install the locked `simulation`
group and follow the [WSL acceptance runbook](../docs/testing/mamba-26-27-sitl.md).

`simulation/validate_mavlink_m.py` is the separate MAMBA-28/29 opt-in scenario:
runtime XML loading, strict position mapping, independent MAVLink wire decoding,
reverse receive, negative CRC and encoder validation probes. It uses its own SITL
instance 32 and sends reports only to a local decoder. See the
[compatibility runbook](../docs/runbooks/mavlink-m.md). `unit/test_participant.py`
runs by default without a simulator or pymavlink.
