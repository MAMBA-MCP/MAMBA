"""MAMBA stdio tools and persistent, configured MAVSDK v4 discovery (F2)."""

import argparse
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
import logging
from pathlib import Path
from typing import Annotated, TypeVar

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools.tool import ToolResult
from mcp.types import CallToolResult, TextContent
from pydantic import Field

if __package__:
    from .connection import VehicleStatus, vehicle_connection
    from . import vehicle_data
    from .navigation import Navigation, NavigationResult
else:
    from connection import VehicleStatus, vehicle_connection
    import vehicle_data
    from navigation import Navigation, NavigationResult

Result = TypeVar("Result")


async def read_vehicle(
    ctx: Context,
    operation: Callable[[vehicle_data.VehicleData], Awaitable[Result]],
) -> Result:
    data = ctx.request_context.lifespan_context["vehicle_data"]
    try:
        return await operation(data)
    except vehicle_data.RetrievalError as exc:
        raise ToolError(str(exc)) from exc


class NavigationToolResult(ToolResult):
    """Keep typed domain errors in structuredContent and mark the MCP error flag."""

    def __init__(self, result: NavigationResult):
        self.result = result
        super().__init__(structured_content=result.model_dump(mode="json"))

    def to_mcp_result(self) -> CallToolResult:
        return CallToolResult(
            content=[TextContent(type="text", text=self.result.model_dump_json())],
            structuredContent=self.result.model_dump(mode="json"),
            isError=self.result.outcome != "accepted",
        )


def create_server(config_path: Path | None = None,
                  navigation_config_path: Path | None = None) -> FastMCP:
    @asynccontextmanager
    async def lifespan(server: FastMCP):
        async with vehicle_connection(config_path) as connection:
            async with vehicle_data.VehicleData(connection) as data:
                context = {"vehicle_connection": connection, "vehicle_data": data}
                if navigation_config_path is None:
                    yield context
                else:
                    async with Navigation.from_config(connection, navigation_config_path) as navigation:
                        yield {**context, "navigation": navigation}

    server = FastMCP("MAMBA", lifespan=lifespan)

    @server.tool
    def ping() -> str:
        """Check that the MAMBA MCP server is responding."""
        return "pong"

    @server.tool(annotations={"readOnlyHint": True})
    async def get_vehicle_status(ctx: Context) -> VehicleStatus:
        """Return configured vehicle availability, identity, and UTC observation times.

        Connection state alone does not establish vehicle health or permission to act.
        """
        connection = ctx.request_context.lifespan_context["vehicle_connection"]
        return replace(connection.status)

    @server.tool(annotations={"readOnlyHint": True})
    async def get_vehicle_information(ctx: Context) -> vehicle_data.Reading[vehicle_data.InformationData]:
        """Read identification and software versions; report unavailable sections explicitly.

        received_at is MAMBA receipt time, not a sensor measurement timestamp.
        """
        return await read_vehicle(ctx, vehicle_data.VehicleData.information)

    @server.tool(annotations={"readOnlyHint": True})
    async def get_vehicle_telemetry(
        fields: vehicle_data.TelemetryFields, ctx: Context,
    ) -> vehicle_data.TelemetryResult:
        """Read selected position, velocity (NED m/s), battery, GPS, health, or flight_state.

        Uses one 10-second deadline; returns partial readings and per-category errors.
        Receipt timestamps differ by category and do not establish sensor freshness.
        """
        return await read_vehicle(ctx, lambda data: data.telemetry(fields))

    if navigation_config_path is not None:
        annotations = {"readOnlyHint": False, "destructiveHint": True,
                       "idempotentHint": False, "openWorldHint": True}
        schema = NavigationResult.model_json_schema()

        async def command(ctx, action, altitude_m=None):
            navigation = ctx.request_context.lifespan_context["navigation"]
            return NavigationToolResult(await navigation.execute(action, altitude_m))

        @server.tool(annotations=annotations, output_schema=schema)
        async def arm(ctx: Context) -> NavigationToolResult:
            """Request arming of the configured SITL vehicle; success is acknowledgment only."""
            return await command(ctx, "arm")

        @server.tool(annotations=annotations, output_schema=schema)
        async def disarm(ctx: Context) -> NavigationToolResult:
            """Request disarming only when SITL is armed and confirmed on ground."""
            return await command(ctx, "disarm")

        @server.tool(annotations=annotations, output_schema=schema)
        async def takeoff(
            altitude_m: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)],
            ctx: Context,
        ) -> NavigationToolResult:
            """Request SITL takeoff to altitude_m above launch ground, within the selected profile.

            Requires prior arming. Success is acknowledgment; observe flight_state and position
            to assess progress. Never automatically retry an uncertain command.
            """
            return await command(ctx, "takeoff", altitude_m)

        @server.tool(annotations=annotations, output_schema=schema)
        async def land(ctx: Context) -> NavigationToolResult:
            """Request SITL landing at its current location; acknowledgment does not mean landed."""
            return await command(ctx, "land")

        @server.tool(annotations=annotations, output_schema=schema)
        async def return_to_launch(ctx: Context) -> NavigationToolResult:
            """Request SITL RTL using autopilot home and RTL parameters; acknowledgment only."""
            return await command(ctx, "return_to_launch")

    return server


mcp = create_server()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Path to vehicle TOML configuration")
    parser.add_argument("--navigation-config", type=Path,
                        help="Explicit opt-in SITL navigation policy (isolated loopback only)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    create_server(args.config, args.navigation_config).run(transport="stdio")
