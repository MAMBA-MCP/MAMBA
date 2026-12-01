"""F1/A01, F2/A02: real stdio MCP sessions and native MAVSDK startup."""

import asyncio
import json
from pathlib import Path
import socket
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = Path(__file__).resolve().parents[2] / 'src/mamba/server.py'
DATA_CALLS = {
    'get_vehicle_information': {},
    'get_vehicle_telemetry': {'fields': ['position']},
}


async def read_status(session):
    result = await session.call_tool('get_vehicle_status', {})
    assert not result.isError, result
    return json.loads(result.content[0].text)


@pytest.mark.parametrize('config_kind', ['absent', 'missing', 'invalid'])
def test_stdio_status_and_ping(tmp_path, config_kind):
    args = [str(SERVER)]
    if config_kind != 'absent':
        path = tmp_path / 'vehicle.toml'
        if config_kind == 'invalid':
            path.write_text('[vehicle]\nsystem_id = 0\n')
        args.extend(['--config', str(path)])

    async def scenario():
        async with asyncio.timeout(20):
            params = StdioServerParameters(command=sys.executable, args=args)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    assert {t.name for t in tools.tools} == {'ping', 'get_vehicle_status'} | set(DATA_CALLS)
                    for tool in tools.tools:
                        if tool.name in DATA_CALLS:
                            assert tool.annotations.readOnlyHint
                            if tool.name == 'get_vehicle_telemetry':
                                assert tool.inputSchema['required'] == ['fields']
                            else:
                                assert tool.inputSchema.get('properties', {}) == {}
                            assert tool.outputSchema is not None
                    status_tool = next(t for t in tools.tools if t.name == 'get_vehicle_status')
                    assert status_tool.annotations.readOnlyHint
                    for name, arguments in DATA_CALLS.items():
                        failure = await session.call_tool(name, arguments)
                        assert failure.isError
                        assert 'not_connected' in failure.content[0].text
                    first = await read_status(session)
                    assert first['state'] == ('unconfigured' if config_kind == 'absent' else 'error')
                    assert first['system_id'] is None
                    result = await session.call_tool('ping', {})
                    assert result.content[0].text == 'pong'
                    second = await read_status(session)
                    assert first['last_changed_at'] == second['last_changed_at']
    asyncio.run(scenario())


def test_native_mavsdk_timeout_keeps_mcp_alive(tmp_path):
    # An ephemeral loopback endpoint with no sender; no hardware is contacted.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    path = tmp_path / 'vehicle.toml'
    path.write_text(f'[vehicle]\nconnection_url = "udpin://127.0.0.1:{port}"\nsystem_id = 1\n')

    async def scenario():
        async with asyncio.timeout(30):
            params = StdioServerParameters(
                command=sys.executable, args=[str(SERVER), '--config', str(path)]
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    status = await read_status(session)
                    assert status['state'] == 'connecting', status
                    assert status['system_id'] == 1
                    while status['state'] != 'error':
                        await asyncio.sleep(.1)
                        status = await read_status(session)
                    assert 'timed out' in status['reason'], status
                    assert status['discovered_system_ids'] == []
                    assert status['last_checked_at'] is not None
                    result = await session.call_tool('ping', {})
                    assert result.content[0].text == 'pong'
    asyncio.run(scenario())


@pytest.mark.parametrize('profile_kind', ['valid', 'missing', 'invalid'])
def test_stdio_navigation_opt_in_errors_keep_reads_alive(tmp_path, profile_kind):
    profile = SERVER.parents[2] / 'config/navigation.sitl.toml'
    if profile_kind != 'valid':
        profile = tmp_path / 'navigation.toml'
        if profile_kind == 'invalid':
            profile.write_text('[navigation]\nenvironment = "hardware"\n')

    async def scenario():
        async with asyncio.timeout(20):
            params = StdioServerParameters(command=sys.executable,
                args=[str(SERVER), '--navigation-config', str(profile)])
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    commands = {'arm', 'disarm', 'takeoff', 'land', 'return_to_launch'}
                    tools = (await session.list_tools()).tools
                    assert {t.name for t in tools} == commands | {
                        'ping', 'get_vehicle_status', 'get_vehicle_information', 'get_vehicle_telemetry'}
                    for tool in tools:
                        if tool.name in commands:
                            assert tool.annotations.readOnlyHint is False
                            assert tool.annotations.destructiveHint and not tool.annotations.idempotentHint
                    result = await session.call_tool('arm', {})
                    assert result.isError
                    assert result.structuredContent['outcome'] == 'rejected'
                    assert result.structuredContent['error']['code'] == (
                        'not_connected' if profile_kind == 'valid' else 'navigation_disabled')
                    assert json.loads(result.content[0].text) == result.structuredContent
                    assert (await session.call_tool('ping')).content[0].text == 'pong'
    asyncio.run(scenario())
