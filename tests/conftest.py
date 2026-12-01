"""Controlled native SDK substitutes for MAMBA-26/27 retrieval tests."""

import asyncio
from collections import Counter
import json
from types import SimpleNamespace

import pytest
from mavsdk.plugins.info import Identification, Version
from mavsdk.plugins.telemetry import (
    Battery, BatteryFunction, FixType, FlightMode, GpsInfo, Health, LandedState, Position, VelocityNed,
)

from mamba.connection import VehicleConfig, VehicleConnection
from mamba import vehicle_data


class FakeVehicle:
    def __init__(self):
        self.connected = True
        self.system_id = 1
        self.autopilot = True

    async def get_system_id(self):
        return self.system_id

    async def is_connected(self):
        return self.connected

    async def has_autopilot(self):
        return self.autopilot


@pytest.fixture
def data_sdk(monkeypatch):
    target = FakeVehicle()
    connection = VehicleConnection(VehicleConfig('udpin://127.0.0.1:14540', 1))
    connection.system = target
    connection.set_state('connected', 'test vehicle')
    harness = SimpleNamespace(
        connection=connection, target=target, telemetry_plugins=[], info_plugins=[],
        reads=Counter(), gates={}, errors={}, empty=set(),
        values={
            'position': Position(40.0, -74.0, 125.5, 0.0),
            'velocity_ned': VelocityNed(0.0, -2.0, 3.0),
            'battery': Battery(id=0, voltage_v=12.5, current_battery_a=0.0,
                               remaining_percent=75.0, temperature_degc=float('nan'),
                               time_remaining_s=float('inf'),
                               battery_function=BatteryFunction.PROPULSION),
            'gps_info': GpsInfo(0, FixType.NO_FIX),
            'health': Health(False, True, False, False, False, True, False),
            'armed': False,
            'in_air': False,
            'landed_state': LandedState.ON_GROUND,
            'flight_mode': FlightMode.HOLD,
            'identification': Identification('hardware-1', 1234567890123456789),
            'version': Version(flight_sw_major=4, flight_sw_minor=6, flight_sw_patch=0,
                               flight_sw_version_type=Version.FlightSoftwareVersionType.RELEASE),
        },
    )

    async def receive(name):
        harness.reads[name] += 1
        gate = harness.gates.get(name)
        if gate is not None:
            await gate.wait()
        if name in harness.errors:
            raise harness.errors[name]
        return harness.values[name]

    class FakeTelemetry:
        def __init__(self, system):
            assert system is target
            self.active = 0
            self.closed = []
            self.destroyed = False
            harness.telemetry_plugins.append(self)

        def __getattr__(self, name):
            if name.startswith('subscribe_'):
                return lambda: self.stream(name.removeprefix('subscribe_'))
            raise AttributeError(name)

        async def stream(self, topic):
            self.active += 1
            try:
                if topic in harness.empty:
                    return
                yield await receive(topic)
            finally:
                self.active -= 1
                self.closed.append(topic)

        def destroy(self):
            assert self.active == 0, 'subscription must close before plugin destruction'
            self.destroyed = True

    class FakeInfo:
        def __init__(self, system):
            assert system is target
            self.active = 0
            self.destroyed = False
            harness.info_plugins.append(self)

        async def get_identification(self):
            return await self.read('identification')

        async def get_version(self):
            return await self.read('version')

        async def read(self, name):
            self.active += 1
            try:
                return await receive(name)
            finally:
                self.active -= 1

        def destroy(self):
            assert self.active == 0, 'native operations must finish before destruction'
            self.destroyed = True

    monkeypatch.setattr(vehicle_data, 'TelemetryAsync', FakeTelemetry)
    monkeypatch.setattr(vehicle_data, 'InfoAsync', FakeInfo)
    return harness


@pytest.fixture
def navigation_fields():
    from mamba.safety import CALIBRATION_AND_GPS, POSITION_ESTIMATE, PREARM_CHECK
    sensors = CALIBRATION_AND_GPS | PREARM_CHECK
    return {
        'HEARTBEAT': {'autopilot': 3, 'type': 2, 'base_mode': 0, 'custom_mode': 4, 'system_status': 3},
        'EXTENDED_SYS_STATE': {'landed_state': 1},
        'SYS_STATUS': {'onboard_control_sensors_present': sensors,
                       'onboard_control_sensors_enabled': sensors,
                       'onboard_control_sensors_health': sensors, 'battery_remaining': 75},
        'GPS_RAW_INT': {'fix_type': 3},
        'GLOBAL_POSITION_INT': {'time_boot_ms': 100, 'lat': 400000000, 'lon': -740000000,
                                'alt': 125000, 'relative_alt': 0},
        'HOME_POSITION': {'latitude': 400000000, 'longitude': -740000000, 'altitude': 125000},
        'EKF_STATUS_REPORT': {'flags': POSITION_ESTIMATE},
    }


@pytest.fixture
def navigation_profile():
    from pathlib import Path
    from mamba.safety import NavigationProfile
    return NavigationProfile.load(Path(__file__).resolve().parents[1] / 'config/navigation.sitl.toml')


@pytest.fixture
def navigation_sdk(data_sdk, navigation_profile, navigation_fields, monkeypatch):
    from mamba import navigation
    data_sdk.target._system = data_sdk.target
    profile = navigation_profile.model_copy(update={'min_command_interval_s': .0001,
                                                     'command_timeout_s': .15})
    harness = SimpleNamespace(connection=data_sdk.connection, fields=navigation_fields,
                              actions=[], observers=[], calls=[], gates={}, errors={}, events=[])

    class FakeDirect:
        def __init__(self, system):
            assert system is data_sdk.target
            self.callbacks = {}
            self.destroyed = False
            harness.observers.append(self)

        def subscribe_message(self, name, callback):
            self.callbacks[name] = callback
            return name

        def unsubscribe_message(self, handle):
            self.callbacks.pop(handle)

        def destroy(self):
            assert not self.callbacks
            self.destroyed = True
            harness.events.append('observer_destroyed')

    class FakeAction:
        def __init__(self, system):
            assert system is data_sdk.target
            self.active = 0
            self.destroyed = False
            harness.actions.append(self)

        def __getattr__(self, name):
            async def invoke(*args):
                harness.calls.append((name, args))
                self.active += 1
                try:
                    if name in harness.gates:
                        await harness.gates[name].wait()
                    if name in harness.errors:
                        raise harness.errors[name]
                finally:
                    self.active -= 1
            return invoke

        def destroy(self):
            assert self.active == 0
            self.destroyed = True
            harness.events.append('action_destroyed')

    async def publish(*, armed=False, landed=1, mode=4):
        async with asyncio.timeout(1):
            while not harness.observers or not harness.observers[-1].callbacks:
                await asyncio.sleep(.001)
        harness.fields['HEARTBEAT'].update(base_mode=128 if armed else 0, custom_mode=mode)
        harness.fields['EXTENDED_SYS_STATE']['landed_state'] = landed
        harness.fields['GLOBAL_POSITION_INT']['time_boot_ms'] += 1
        observer = harness.observers[-1]
        for name, fields in harness.fields.items():
            message = SimpleNamespace(message_name=name, system_id=1, component_id=1,
                                      fields_json=json.dumps(fields))
            observer.callbacks[name](message, None)
        await asyncio.sleep(0)

    harness.publish = publish
    harness.service = navigation.Navigation(harness.connection, profile)
    monkeypatch.setattr(navigation, 'MavlinkDirect', FakeDirect)
    monkeypatch.setattr(navigation, 'ActionAsync', FakeAction)
    return harness
