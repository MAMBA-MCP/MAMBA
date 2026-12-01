"""MAMBA-31/35: optional MCP catalog, typed ACKs and structured tool errors."""

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path

from fastmcp import Client

from mamba import server

COMMANDS = {'arm', 'disarm', 'takeoff', 'land', 'return_to_launch'}
READS = {'ping', 'get_vehicle_status', 'get_vehicle_information', 'get_vehicle_telemetry'}


def test_navigation_catalog_results_and_responsiveness(navigation_sdk, data_sdk, monkeypatch):
    @asynccontextmanager
    async def fake_connection(path):
        yield navigation_sdk.connection

    monkeypatch.setattr(server, 'vehicle_connection', fake_connection)
    monkeypatch.setattr(server.Navigation, 'from_config', lambda *args: navigation_sdk.service)

    async def scenario():
        async with Client(server.create_server(navigation_config_path=Path('unused.toml'))) as client:
            await navigation_sdk.publish()
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert set(tools) == READS | COMMANDS
            for name in COMMANDS:
                tool = tools[name]
                assert tool.annotations.readOnlyHint is False
                assert tool.annotations.destructiveHint is True
                assert tool.annotations.idempotentHint is False
                assert set(tool.inputSchema.get('properties', {})) == ({'altitude_m'} if name == 'takeoff' else set())
                assert {'command_id', 'system_id', 'action', 'outcome', 'error'} <= set(tool.outputSchema['properties'])
            assert tools['takeoff'].inputSchema['required'] == ['altitude_m']
            for value in [True, '5', -1, 0]:
                result = await client.call_tool('takeoff', {'altitude_m': value}, raise_on_error=False)
                assert result.is_error
            assert not navigation_sdk.calls
            denied = await client.call_tool('takeoff', {'altitude_m': 5}, raise_on_error=False)
            assert denied.is_error
            payload = json.loads(denied.content[0].text)
            assert payload['outcome'] == 'rejected' and payload['error']['code'] == 'invalid_state'
            assert denied.structured_content == payload
            assert (await client.call_tool('ping')).content[0].text == 'pong'
            accepted = await client.call_tool('arm')
            assert accepted.structured_content['outcome'] == 'accepted'
            assert accepted.structured_content['sdk_result'] == 'SUCCESS'

            # Native command waiting must not block read-only MCP requests.
            await navigation_sdk.publish(armed=True, landed=2)
            gate = navigation_sdk.gates['land'] = asyncio.Event()
            request = asyncio.create_task(client.call_tool('land', raise_on_error=False))
            async with asyncio.timeout(1):
                while not any(name == 'land' for name, args in navigation_sdk.calls):
                    await asyncio.sleep(.001)
            assert (await client.call_tool('ping')).content[0].text == 'pong'
            telemetry = await client.call_tool('get_vehicle_telemetry', {'fields': ['flight_state']})
            state = telemetry.structured_content['readings']['flight_state']['data']
            assert state == {'armed': False, 'in_air': False, 'landed_state': 'ON_GROUND', 'flight_mode': 'HOLD'}
            failed = await request
            assert failed.is_error and failed.structured_content['outcome'] == 'outcome_unknown'
            gate.set()
    asyncio.run(scenario())


def test_default_catalog_remains_read_only():
    async def scenario():
        async with Client(server.create_server()) as client:
            assert {tool.name for tool in await client.list_tools()} == READS
    asyncio.run(scenario())
