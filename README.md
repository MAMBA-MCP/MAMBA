# MAMBA

MCP-enabled Autonomous MAVLink-M Bridge for AI.

MAMBA is a Python MCP server that connects AI agents to MAVLink vehicles through the native **MAVSDK v4 asyncio API** (`mavsdk.asyncio`). It uses **FastMCP 2** and stdio transport. State-changing tools pass through deterministic command guards before reaching MAVSDK. The [proposal](<Mamba(revised).pdf>) is the requirements baseline; its original dates are planning targets, not completion claims.

## Current status

| Capability | Implementation and evidence |
| --- | --- |
| MCP foundation and vehicle connection — F1, MAMBA-2 / F2 | `ping`, configured discovery of one expected system ID, persistent connection, status, disconnect detection and recovery |
| Vehicle information and telemetry — MAMBA-26 / MAMBA-27 | Identification/version and selected position, velocity, battery, GPS, health and flight-state readings; [read-only SITL evidence](docs/testing/mamba-26-27-sitl.md) |
| Basic navigation — MAMBA-3 / F3 | Explicit SITL opt-in for arm, disarm, takeoff, land and RTL, with parameter/state/source/age guards; [flight acceptance evidence](docs/testing/mamba-3-sitl.md) |
| MAVLink-M experiment — MAMBA-28/29/30, partial F12 | Pinned XML loading and a typed `PARTICIPANT_POSITION` helper with independent loopback wire validation; [compatibility and limits](docs/runbooks/mavlink-m.md) |

Normal startup exposes **four tools**. Selecting a navigation profile adds **five action tools**, for nine total. Hardware navigation, production safety and authorization, comprehensive manual override, multi-vehicle routing and Gazebo integration remain planned. The MAVLink-M helper is not an MCP tool or production publisher; general payload support remains unimplemented.

## Quick start

Use Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/). From the repository root:

```bash
uv sync --locked
uv run --locked python src/mamba/server.py
```

The server waits for MCP messages on stdin; stdout carries protocol traffic and diagnostics go to stderr. An MCP client launches the subprocess, discovers its tools and calls them. Without `--config`, `ping` returns `pong` and vehicle status is `unconfigured`.

## Configure vehicle discovery

Select the [example configuration](config/vehicle.example.toml) explicitly:

```bash
uv run --locked python src/mamba/server.py --config config/vehicle.example.toml
```

The checked-in example uses `udpin://0.0.0.0:14540` and system ID `1`. This wildcard address listens on all local IPv4 interfaces; it is suitable for read-only discovery but cannot enable navigation. The file is never loaded automatically.

For isolated local SITL, save this loopback configuration as `/tmp/mamba-vehicle-sitl.toml`, adjusting the port and expected ID if needed:

```toml
[vehicle]
connection_url = "udpin://127.0.0.1:14540"
system_id = 1
```

```bash
uv run --locked python src/mamba/server.py --config /tmp/mamba-vehicle-sitl.toml
```

Configure SITL or its MAVProxy route to send MAVLink to the receiver's address and port. `system_id` must match the autopilot's MAVLink system ID and be an integer from 1 to 255. Recent ArduPilot firmware names the parameter `MAV_SYSID`; older versions use `SYSID_THISMAV`. Other discovered autopilots never replace the configured target.

Discovery uses a 10-second window, a 5-second retry interval and 1-second polling. Disconnect detection also depends on MAVSDK's heartbeat timeout. Configuration/connection failures appear in status while the MCP server remains available. Restart the subprocess after configuration changes. See the [connection runbook](docs/runbooks/connection.md) for the full schema, supported transports and acceptance limits.

## Connect an MCP client

Configure a client that supports local stdio servers using absolute paths. A typical configuration is:

```json
{
  "mcpServers": {
    "MAMBA": {
      "command": "/absolute/path/to/uv",
      "args": [
        "run", "--locked",
        "--project", "/absolute/path/to/MAMBA",
        "python", "/absolute/path/to/MAMBA/src/mamba/server.py",
        "--config", "/absolute/path/to/vehicle.toml"
      ]
    }
  }
}
```

Adapt the wrapper to your client. Omit `--config` and its value for unconfigured operation. To enable SITL actions, append `--navigation-config` and the absolute path to `config/navigation.sitl.toml`. Use a loopback vehicle configuration for that mode. The client owns the process; avoid a second manually launched server listening on the same MAVLink port. MAMBA currently has no HTTP endpoint.

## Read-only tools

| Tool | Arguments | Result |
| --- | --- | --- |
| `ping` | `{}` | `pong` |
| `get_vehicle_status` | `{}` | Configured ID, connection state/reason, UTC observation/change times and discovered autopilot IDs |
| `get_vehicle_information` | `{}` | Identification and software versions, with available sections and explicit partial errors |
| `get_vehicle_telemetry` | `{"fields":["position","battery","flight_state"]}` | Selected typed readings, individual receipt times and per-category errors |

Telemetry requires **1–6 unique categories** from `position`, `velocity`, `battery`, `gps`, `health` and `flight_state`, with no default selection. `flight_state` contains `armed`, `in_air`, `landed_state` and `flight_mode`; enum values retain SDK names.

Requested categories run concurrently under one 10-second acquisition deadline. Available readings return even when another category fails; no successful categories produces a tool error. Results contain `system_id`, `readings` and `errors`; unrequested categories are omitted. Subscriptions close after each call. Unknown numeric measurements are `null`, while valid zero values and false flags are preserved.

`received_at` records MAMBA receipt/assembly time, not sensor measurement time or validated freshness. Categories, including the components of `flight_state`, are not atomic snapshots. Read-only results and connection status do not authorize flight actions. See the [vehicle data runbook](docs/runbooks/vehicle-data.md) for fields, units, errors, cleanup and migration from the removed individual telemetry tools.

Connection states are `unconfigured`, `connecting`, `connected`, `disconnected` and `error`.

## Optional SITL navigation

Use an isolated local simulator and the loopback vehicle file above:

```bash
uv run --locked python src/mamba/server.py \
  --config /tmp/mamba-vehicle-sitl.toml \
  --navigation-config config/navigation.sitl.toml
```

The [navigation profile](config/navigation.sitl.toml) is a separate, explicit simulation opt-in. Literal loopback UDP/TCP is required; wildcard listeners, hostnames, remote endpoints and serial connections are refused for commands. Loopback does not authenticate SITL: the operator must ensure no physical vehicle is bridged to this route. An invalid profile leaves the action tools discoverable but disabled, while read-only tools remain usable.

| Additional tool | Arguments | Purpose |
| --- | --- | --- |
| `arm` | `{}` | Arm when disarmed, on ground, in GUIDED mode and launch-ready |
| `disarm` | `{}` | Disarm only when armed and confirmed on ground |
| `takeoff` | `{"altitude_m":5.0}` | Request takeoff to a profile-permitted height after arming |
| `land` | `{}` | Request landing while airborne or taking off |
| `return_to_launch` | `{}` | Request RTL with valid position/home evidence and an allowed state |

The simulation profile sets takeoff bounds of **1–10 m**, minimum launch battery **20%**, required dynamic-update age **3 s**, minimum dispatch interval **1 s** and acknowledgment deadline **10 s**. The operator/GCS selects GUIDED and supplies required telemetry before arming. MAMBA validates its own source-filtered observations and connection generation before dispatch; agent-facing telemetry is not its command authorization.

Results distinguish `accepted`, `rejected`, `failed` and `outcome_unknown`. **Accepted means acknowledgment, not completed flight.** Observe position and `flight_state` separately. Never automatically retry uncertain work: native execution may continue after timeout/cancellation. Uncertain outcomes, post-control link changes or unexpected armed mode changes block further commands until operator reconciliation and deliberate restart. Read-only tools remain available.

RTL uses the autopilot's home and RTL settings; takeoff bounds do not cap RTL altitude or guarantee landing. Full parameter/state rules, structured result fields and recovery steps are in the [navigation runbook](docs/runbooks/navigation.md).

## Development and validation

```bash
uv run --locked pytest -q
git diff --check
```

The latest [recorded validation](docs/development.md#mamba-3--f3-navigation-validation--2026-11-30) passed **222 tests** on 2026-11-30. Coverage includes configuration, identity/state/age guards, telemetry errors and cleanup, command concurrency/rate limits, native work after timeout/cancellation, and four/nine-tool stdio catalogs. Two upstream Authlib deprecation warnings remain.

The [simulation guide](simulation/README.md) provides manual setup and these opt-in acceptance paths:

| Scenario | Evidence |
| --- | --- |
| Stationary read-only discovery/data and failures — MAMBA-26/27 | [Independent wire comparisons, cancellation, disconnect/recovery](docs/testing/mamba-26-27-sitl.md) |
| Basic flight — MAMBA-3 / F3 | [Arm/disarm, 5 m takeoff/land, RTL, denied-command wire checks and cleanup](docs/testing/mamba-3-sitl.md) |
| MAVLink-M XML/position compatibility — MAMBA-28/29 | [Pinned schema, two-way loopback wire validation and limits](docs/testing/mamba-28-29-sitl.md) |

These harnesses launch their own simulators with isolated state. They are separate from pytest and do not establish hardware readiness or complete proposal acceptance. Complete applicable simulation validation before incremental hardware testing; follow the [hardware runbook](docs/runbooks/hardware.md).

Dependencies are declared in `pyproject.toml` and pinned in `uv.lock`. Use `uv add <dependency>` or `uv add --dev <dependency>` and commit manifest/lockfile changes together. No formatter, linter or coverage threshold is configured. See [development setup](docs/development.md) and the historical [telemetry interface size comparison](benchmarks/telemetry-interface.md).

## Repository and documentation

| Location | Contents |
| --- | --- |
| [src/mamba/server.py](src/mamba/server.py) | FastMCP registration, lifespan and CLI startup |
| [src/mamba/connection.py](src/mamba/connection.py) | Vehicle configuration, discovery, availability and SDK lifecycle |
| [src/mamba/vehicle_data.py](src/mamba/vehicle_data.py) | Read-only retrieval, response models and cleanup |
| [src/mamba/navigation.py](src/mamba/navigation.py) | SITL actions, private observations and native-operation lifetime |
| [src/mamba/safety.py](src/mamba/safety.py) | Strict simulation profile and deterministic command policy |
| [src/mamba/participant.py](src/mamba/participant.py) | Typed own-position helper for the pinned MAVLink-M experiment |
| [config/](config/README.md) | Vehicle connection example, SITL navigation profile and reserved production definitions |
| [tests/](tests/README.md) | Unit/stdio integration tests and opt-in simulation harnesses |
| [simulation/](simulation/README.md) | ArduCopter setup, manual checks and acceptance commands; future scenario assets |
| [benchmarks/](benchmarks/README.md) | Interface measurements and reserved future benchmark assets |
| [docs/](docs/README.md) | Requirements, architecture, runbooks and acceptance evidence |

Start with [AGENTS.md](AGENTS.md), the [architecture](docs/architecture.md) and [requirements](docs/requirements.md). Track unresolved choices in [open decisions](docs/decisions.md), and map implementation evidence to the [acceptance matrix](docs/testing/acceptance-matrix.md) and [safety requirements](docs/safety.md).

## License

[MIT](LICENSE).
