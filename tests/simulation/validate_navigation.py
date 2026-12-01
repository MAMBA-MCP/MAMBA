"""Opt-in MAMBA-3 flight acceptance on a newly launched, isolated ArduCopter SITL.

Never points at an existing vehicle. GCS setup writes affect only this owned
simulator's disposable EEPROM; production command tools do not expose them.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pymavlink.dialects.v20 import ardupilotmega as mavlink

from validate_read_only import ROOT, Router, check, free_port, utc_now, wait_state

PROFILE = ROOT / 'config/navigation.sitl.toml'
RTL_PROFILES = [
    {'RTL_ALT_M': 5, 'RTL_ALT_FINAL_M': 0, 'RTL_CLIMB_MIN_M': 0, 'RTL_LOIT_TIME': 0},
    {'RTL_ALT': 500, 'RTL_ALT_FINAL': 0, 'RTL_CLIMB_MIN': 0, 'RTL_LOIT_TIME': 0},
]


class FlightRouter(Router):
    def __init__(self, mamba_port):
        super().__init__(mamba_port)
        self.sent = []
        self.outbound_parser = mavlink.MAVLink(None)
        self.outbound_parser.robust_parsing = True

    def datagram_received(self, data, address):
        if address == self.mamba_address:
            for message in self.outbound_parser.parse_buffer(data) or []:
                if message.get_type() in {'COMMAND_LONG', 'COMMAND_INT', 'SET_MODE'}:
                    self.sent.append({'received_at': utc_now(), 'monotonic': time.monotonic(),
                                      'system_id': message.get_srcSystem(),
                                      'component_id': message.get_srcComponent(),
                                      'message': message.to_dict()})
        super().datagram_received(data, address)

    def latest(self, name):
        matches = [entry for entry in self.observations
                   if entry['system_id'] == 1 and entry['component_id'] == 1
                   and entry['message']['mavpackettype'] == name]
        return matches[-1] if matches else None


async def invoke(session, report, name, arguments=None):
    started = time.monotonic()
    result = await session.call_tool(name, arguments or {})
    value = result.content[0].text if name == 'ping' else result.structuredContent
    if value is None:
        text = result.content[0].text
        value = text if name == 'ping' else json.loads(text)
    entry = {'tool': name, 'arguments': arguments or {}, 'observed_at': utc_now(),
             'elapsed_s': round(time.monotonic() - started, 3),
             'is_error': result.isError, 'value': value}
    report['calls'].append(entry)
    return entry


@asynccontextmanager
async def mcp_session(output, config):
    params = StdioServerParameters(command=sys.executable,
        args=[str(ROOT / 'src/mamba/server.py'), '--config', str(config),
              '--navigation-config', str(PROFILE)])
    with (output / 'mcp-navigation.log').open('w') as log:
        async with stdio_client(params, errlog=log) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def observe(router, report, label, predicate, timeout=70):
    started = time.monotonic()
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.1)
    latest = {name: router.latest(name) for name in
              ['HEARTBEAT', 'EXTENDED_SYS_STATE', 'GLOBAL_POSITION_INT', 'SYS_STATUS',
               'GPS_RAW_INT', 'EKF_STATUS_REPORT', 'HOME_POSITION']}
    check(all(value is None or time.monotonic() - value['monotonic'] < 3
              for name, value in latest.items() if name != 'HOME_POSITION'), latest)
    result = {'label': label, 'observed_at': utc_now(),
              'elapsed_s': round(time.monotonic() - started, 3), 'wire': latest}
    report['observations'].append(result)
    return result


def armed(router):
    heartbeat = router.latest('HEARTBEAT')
    return heartbeat is not None and bool(heartbeat['message']['base_mode'] & 128)


def landed(router):
    extended = router.latest('EXTENDED_SYS_STATE')
    return extended is not None and extended['message']['landed_state'] == mavlink.MAV_LANDED_STATE_ON_GROUND


def altitude(router):
    position = router.latest('GLOBAL_POSITION_INT')
    return position['message']['relative_alt'] / 1000 if position else -1000


async def accepted(session, report, name, arguments=None):
    # The server rejects excessive rates; the harness schedules actions explicitly.
    await asyncio.sleep(1.1)
    result = await invoke(session, report, name, arguments)
    check(not result['is_error'] and result['value']['outcome'] == 'accepted', result)
    return result


async def run_flights(args, report, router, config, send, encoder):
    async with mcp_session(args.output, config) as session:
        report['connection'] = await wait_state(session, 'connected')
        tools = (await session.list_tools()).tools
        check({tool.name for tool in tools} == {
            'ping', 'get_vehicle_status', 'get_vehicle_information', 'get_vehicle_telemetry',
            'arm', 'disarm', 'takeoff', 'land', 'return_to_launch'}, tools)
        report['catalog'] = [tool.model_dump(mode='json', by_alias=True) for tool in tools]
        # Operator/GCS setup of the owned simulator; no force-arm or disabled checks.
        send(encoder.set_mode_encode(1, mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, 4))
        await observe(router, report, 'guided', lambda: router.latest('HEARTBEAT')
                      and router.latest('HEARTBEAT')['message']['custom_mode'] == 4)
        async with asyncio.timeout(90):
            while True:
                result = await invoke(session, report, 'get_vehicle_telemetry',
                    {'fields': ['health', 'position', 'battery', 'flight_state']})
                if (not result['is_error'] and not result['value']['errors']
                        and result['value']['readings']['health']['data']['is_armable']
                        and all(router.latest(name) for name in ['HOME_POSITION', 'EKF_STATUS_REPORT'])):
                    break
                await asyncio.sleep(1)
        # Invalid transitions must not reach the flight-command wire boundary.
        before = len(router.sent)
        denied = await invoke(session, report, 'takeoff', {'altitude_m': 5})
        check(denied['is_error'] and denied['value']['error']['code'] == 'invalid_state', denied)
        await asyncio.sleep(.2)
        flight_ids = {mavlink.MAV_CMD_COMPONENT_ARM_DISARM, mavlink.MAV_CMD_NAV_TAKEOFF,
                      mavlink.MAV_CMD_NAV_LAND, mavlink.MAV_CMD_NAV_RETURN_TO_LAUNCH}
        check(not any(entry['message'].get('command') in flight_ids for entry in router.sent[before:]),
              'Rejected takeoff reached the wire')

        await accepted(session, report, 'arm')
        await observe(router, report, 'armed_ground', lambda: armed(router) and landed(router))
        await accepted(session, report, 'disarm')
        await observe(router, report, 'explicit_disarm', lambda: not armed(router) and landed(router))

        # Recheck disarmed pre-arm readiness after the deliberate disarm.
        await asyncio.sleep(2)
        await accepted(session, report, 'arm')
        await observe(router, report, 'armed_for_takeoff', lambda: armed(router) and landed(router))
        await accepted(session, report, 'takeoff', {'altitude_m': 5})
        await observe(router, report, 'takeoff_5m', lambda: armed(router) and not landed(router)
                      and abs(altitude(router) - 5) <= .5)
        telemetry = await invoke(session, report, 'get_vehicle_telemetry',
                                 {'fields': ['position', 'battery', 'flight_state']})
        check(not telemetry['is_error'] and not telemetry['value']['errors'], telemetry)
        state = telemetry['value']['readings']['flight_state']['data']
        check(state['armed'] and state['in_air'], state)
        before = len(router.sent)
        denied = await invoke(session, report, 'disarm')
        check(denied['is_error'] and denied['value']['error']['code'] == 'invalid_state', denied)
        await asyncio.sleep(.2)
        check(not any(entry['message'].get('command') == mavlink.MAV_CMD_COMPONENT_ARM_DISARM
                      for entry in router.sent[before:]), 'Mid-air disarm reached the wire')
        await accepted(session, report, 'land')
        await observe(router, report, 'landed_and_auto_disarmed', lambda: not armed(router) and landed(router))

        # A second sortie tests RTL with explicit simulator parameters.
        send(encoder.set_mode_encode(1, mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, 4))
        await observe(router, report, 'guided_again', lambda: router.latest('HEARTBEAT')['message']['custom_mode'] == 4)
        await asyncio.sleep(2)
        await accepted(session, report, 'arm')
        await observe(router, report, 'armed_for_rtl', lambda: armed(router) and landed(router))
        await accepted(session, report, 'takeoff', {'altitude_m': 5})
        await observe(router, report, 'rtl_start_altitude', lambda: armed(router) and not landed(router)
                      and abs(altitude(router) - 5) <= .5)
        await accepted(session, report, 'return_to_launch')
        await observe(router, report, 'rtl_mode', lambda: router.latest('HEARTBEAT')['message']['custom_mode'] == 6)
        await observe(router, report, 'rtl_landed_and_disarmed', lambda: not armed(router) and landed(router))
        check((await invoke(session, report, 'ping'))['value'] == 'pong', 'MCP stopped responding')


async def main(args, report):
    loop = asyncio.get_running_loop()
    router = FlightRouter(free_port())
    transport, _ = await loop.create_datagram_endpoint(lambda: router, local_addr=('127.0.0.1', 0))
    router_port = transport.get_extra_info('sockname')[1]
    config = args.output / 'vehicle.toml'
    config.write_text(f'[vehicle]\nconnection_url = "udpin://127.0.0.1:{router.mamba_address[1]}"\nsystem_id = 1\n')
    defaults = args.ardupilot / 'Tools/autotest/default_params/copter.parm'
    command = [str(args.binary), '--model', 'quad', '--home', '40,-74,125,0', '--defaults', str(defaults),
               '--sysid', '1', '--instance', '32', '--serial0', f'udpclient:127.0.0.1:{router_port}']
    report.update(simulator_command=command, vehicle_config=config.read_text(),
                  navigation_profile=PROFILE.read_text(),
                  observations=[], calls=[])
    process, background = None, None
    encoder = mavlink.MAVLink(None, srcSystem=255, srcComponent=190)

    def send(message):
        transport.sendto(message.pack(encoder), router.simulator_address)

    async def request_state():
        while True:
            # Explicit GCS subscriptions in the disposable simulator, outside MAMBA.
            send(encoder.request_data_stream_encode(1, 1, mavlink.MAV_DATA_STREAM_ALL, 4, 1))
            for message_id in [mavlink.MAVLINK_MSG_ID_HOME_POSITION,
                               mavlink.MAVLINK_MSG_ID_EXTENDED_SYS_STATE,
                               mavlink.MAVLINK_MSG_ID_EKF_STATUS_REPORT]:
                send(encoder.command_long_encode(1, 1, mavlink.MAV_CMD_REQUEST_MESSAGE,
                                                 0, message_id, 0, 0, 0, 0, 0, 0))
            await asyncio.sleep(1)

    try:
        with (args.output / 'sitl.log').open('w') as log:
            process = await asyncio.create_subprocess_exec(*command, cwd=args.output,
                stdout=log, stderr=asyncio.subprocess.STDOUT)
            await router.wait_for('HEARTBEAT')
            background = asyncio.create_task(request_state())
            await observe(router, report, 'boot_ready', lambda:
                router.latest('HEARTBEAT')['message']['system_status'] in {3, 4})
            # Newer ArduCopter versions express RTL altitude in metres. Discover
            # parameter names from this binary rather than assuming cm names.
            values = {}
            async with asyncio.timeout(15):
                while not any(all(name in values for name in profile) for profile in RTL_PROFILES):
                    for name in {name for profile in RTL_PROFILES for name in profile}:
                        send(encoder.param_request_read_encode(1, 1, name.encode(), -1))
                    await asyncio.sleep(1)
                    values = {entry['message']['param_id']: entry['message']['param_value']
                              for entry in router.observations
                              if entry['message']['mavpackettype'] == 'PARAM_VALUE'}
            rtl_parameters = next(profile for profile in RTL_PROFILES if all(name in values for name in profile))
            report['rtl_parameters'] = rtl_parameters
            async with asyncio.timeout(15):
                while True:
                    for name, value in rtl_parameters.items():
                        send(encoder.param_set_encode(1, 1, name.encode(), float(value), mavlink.MAV_PARAM_TYPE_REAL32))
                    await asyncio.sleep(1)
                    values.update({entry['message']['param_id']: entry['message']['param_value']
                                   for entry in router.observations
                                   if entry['message']['mavpackettype'] == 'PARAM_VALUE'})
                    if all(values.get(name) == value for name, value in rtl_parameters.items()):
                        break
            report['confirmed_rtl_parameters'] = {name: values[name] for name in rtl_parameters}
            async with asyncio.timeout(360):
                await run_flights(args, report, router, config, send, encoder)
    finally:
        if background is not None:
            background.cancel()
            await asyncio.gather(background, return_exceptions=True)
        transport.close()
        if process is not None:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 10)
                except TimeoutError:
                    process.kill()
                    await process.wait()
            report['simulator_exit_code'] = process.returncode
        report['mamba_commands'] = router.sent
        with (args.output / 'wire-observations.jsonl').open('w') as wire:
            for entry in router.observations:
                wire.write(json.dumps(entry, default=lambda value: list(value)
                                      if isinstance(value, (bytes, bytearray)) else str(value)) + '\n')
        report['wire_observation_count'] = len(router.observations)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ardupilot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New disposable evidence directory')
    args = parser.parse_args()
    args.ardupilot = args.ardupilot.resolve()
    args.binary = args.ardupilot / 'build/sitl/bin/arducopter'
    check(args.binary.is_file(), f'Build ArduCopter SITL first: {args.binary}')
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    report = {'started_at': utc_now(), 'platform': platform.platform(), 'python': sys.version,
              'versions': {name: version(name) for name in ['fastmcp', 'mavsdk', 'mcp', 'pymavlink']},
              'binary_sha256': hashlib.sha256(args.binary.read_bytes()).hexdigest(),
              'defaults_sha256': hashlib.sha256((args.ardupilot /
                  'Tools/autotest/default_params/copter.parm').read_bytes()).hexdigest(),
              'ardupilot_source_revision': subprocess.check_output(
                  ['git', '-C', str(args.ardupilot), 'rev-parse', 'HEAD'], text=True).strip(),
              'mamba_base_revision': subprocess.check_output(
                  ['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
              'source_sha256': {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in [*sorted((ROOT / 'src/mamba').glob('*.py')), PROFILE,
                               Path(__file__).resolve(), ROOT / 'uv.lock', ROOT / 'pyproject.toml']},
              'passed': False}
    try:
        asyncio.run(main(args, report))
        report['passed'] = True
    except BaseException as exc:
        report['failure'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        report['finished_at'] = utc_now()
        (args.output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps({'passed': report['passed'], 'report': str(args.output / 'report.json')}))
