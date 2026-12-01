"""MAMBA-33/35: command ownership, source filtering, failures and cancellation."""

import asyncio
from dataclasses import replace
import json
import time
from types import SimpleNamespace

import pytest
from mavsdk.asyncio.plugins.action import ActionError, ActionResult

from mamba.navigation import Navigation


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(.001)


@pytest.mark.parametrize('action,armed,landed,expected', [
    ('arm', False, 1, ['arm']), ('disarm', True, 1, ['disarm']),
    ('takeoff', True, 1, ['set_takeoff_altitude', 'takeoff']),
    ('land', True, 2, ['land']), ('return_to_launch', True, 2, ['return_to_launch']),
])
def test_acknowledgment_and_cleanup(navigation_sdk, action, armed, landed, expected):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish(armed=armed, landed=landed)
            result = await service.execute(action, 5 if action == 'takeoff' else None)
            assert result.outcome == 'accepted', result
            assert result.sdk_result == 'SUCCESS' and result.error is None
            assert result.system_id == 1 and result.command_id and result.reported_at.endswith('+00:00')
            assert [name for name, args in navigation_sdk.calls] == expected
            assert all(p.destroyed for p in navigation_sdk.actions)
            # The acknowledgment must not replace observed state with assumed completion.
            assert bool(service.observations['HEARTBEAT'].fields['base_mode'] & 128) == armed
        assert all(p.destroyed for p in navigation_sdk.observers)
    asyncio.run(scenario())


@pytest.mark.parametrize('kind', ['missing', 'stale', 'wrong_id', 'disconnected', 'unhealthy'])
def test_rejections_never_dispatch(navigation_sdk, kind):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            if kind == 'missing':
                service.observations.pop('SYS_STATUS')
            elif kind == 'stale':
                sample = service.observations['SYS_STATUS']
                service.observations['SYS_STATUS'] = replace(sample, received_monotonic=time.monotonic() - 4)
            elif kind == 'wrong_id':
                navigation_sdk.connection.system.system_id = 2
            elif kind == 'disconnected':
                navigation_sdk.connection.set_state('disconnected', 'test loss')
            elif kind == 'unhealthy':
                service.observations['SYS_STATUS'].fields['battery_remaining'] = 0
            result = await service.execute('arm')
            assert result.outcome == 'rejected', result
            assert not navigation_sdk.calls and not navigation_sdk.actions
    asyncio.run(scenario())


@pytest.mark.parametrize('system_id,component_id', [(2, 1), (1, 2)])
def test_other_sources_ignored(navigation_sdk, system_id, component_id):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            service.observations.clear()
            for name, fields in navigation_sdk.fields.items():
                service._receive(SimpleNamespace(message_name=name, system_id=system_id,
                                                component_id=component_id, fields_json=json.dumps(fields)),
                                 time.monotonic(), navigation_sdk.connection.generation)
            assert not service.observations
            assert (await service.execute('arm')).error.code == 'missing_state'
            assert not navigation_sdk.calls
    asyncio.run(scenario())


def test_rate_limit(navigation_sdk):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            service._last_dispatch = time.monotonic()
            service.profile = service.profile.model_copy(update={'min_command_interval_s': 10.0})
            result = await service.execute('arm')
            assert result.error.code == 'rate_limited'
            assert not navigation_sdk.calls
    asyncio.run(scenario())


def test_timeout_tracks_native_and_blocks_retries(navigation_sdk):
    async def scenario():
        gate = navigation_sdk.gates['arm'] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            result = await service.execute('arm')
            assert result.outcome == 'outcome_unknown'
            assert navigation_sdk.actions[0].active == 1
            assert (await service.execute('arm')).error.code == 'busy'
            gate.set()
            await until(lambda: not service._tasks)
            assert navigation_sdk.actions[0].destroyed
            assert (await service.execute('arm')).error.code == 'navigation_blocked'
            assert len(navigation_sdk.calls) == 1
    asyncio.run(scenario())


def test_cancel_during_altitude_setup_never_takes_off(navigation_sdk):
    async def scenario():
        gate = navigation_sdk.gates['set_takeoff_altitude'] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish(armed=True)
            request = asyncio.create_task(service.execute('takeoff', 5))
            await until(lambda: navigation_sdk.calls)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert navigation_sdk.actions[0].active == 1
            gate.set()
            await until(lambda: not service._tasks)
            assert [name for name, args in navigation_sdk.calls] == ['set_takeoff_altitude']
            assert service._blocked
    asyncio.run(scenario())


def test_timeout_during_altitude_setup_never_takes_off(navigation_sdk):
    async def scenario():
        gate = navigation_sdk.gates['set_takeoff_altitude'] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish(armed=True)
            result = await service.execute('takeoff', 5)
            assert result.outcome == 'outcome_unknown'
            gate.set()
            await until(lambda: not service._tasks)
            assert [name for name, args in navigation_sdk.calls] == ['set_takeoff_altitude']
    asyncio.run(scenario())


@pytest.mark.parametrize('result,outcome', [(ActionResult.COMMAND_DENIED, 'rejected'),
                                         (ActionResult.FAILED, 'failed'),
                                         (ActionResult.TIMEOUT, 'outcome_unknown')])
def test_sdk_results(navigation_sdk, result, outcome):
    async def scenario():
        navigation_sdk.errors['arm'] = ActionError(result, 'arm')
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            response = await service.execute('arm')
            assert response.outcome == outcome
            assert response.sdk_result == result.name
            assert bool(service._blocked) == (outcome == 'outcome_unknown')
    asyncio.run(scenario())


def test_concurrent_requests_do_not_queue(navigation_sdk):
    async def scenario():
        gate = navigation_sdk.gates['arm'] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            first = asyncio.create_task(service.execute('arm'))
            await until(lambda: navigation_sdk.calls)
            second = await service.execute('arm')
            assert second.error.code == 'busy'
            gate.set()
            assert (await first).outcome == 'accepted'
            assert len(navigation_sdk.calls) == 1
    asyncio.run(scenario())


@pytest.mark.parametrize('stage', ['arm', 'set_takeoff_altitude'])
def test_reconnect_during_request_never_returns_old_acceptance(navigation_sdk, stage):
    async def scenario():
        gate = navigation_sdk.gates[stage] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish(armed=stage != 'arm')
            request = asyncio.create_task(service.execute('arm' if stage == 'arm' else 'takeoff',
                                                          None if stage == 'arm' else 5))
            await until(lambda: navigation_sdk.calls)
            navigation_sdk.connection.set_state('disconnected', 'lost')
            navigation_sdk.connection.set_state('connected', 'recovered')
            gate.set()
            assert (await request).outcome == 'outcome_unknown'
            assert 'takeoff' not in [name for name, args in navigation_sdk.calls]
            assert service._blocked
    asyncio.run(scenario())


def test_external_mode_change_latches_but_expected_land_does_not(navigation_sdk):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish(armed=True, landed=2)
            assert (await service.execute('land')).outcome == 'accepted'
            await navigation_sdk.publish(armed=True, landed=4, mode=9)
            assert service._blocked is None
            await navigation_sdk.publish(armed=True, landed=2, mode=0)
            assert service._blocked
            await navigation_sdk.publish(armed=True, landed=2, mode=4)
            assert (await service.execute('land')).error.code == 'navigation_blocked'
    asyncio.run(scenario())


def test_shutdown_waits_for_native_then_unsubscribes(navigation_sdk):
    async def scenario():
        service = await navigation_sdk.service.__aenter__()
        await navigation_sdk.publish()
        gate = navigation_sdk.gates['arm'] = asyncio.Event()
        request = asyncio.create_task(service.execute('arm'))
        await until(lambda: navigation_sdk.calls)
        shutdown = asyncio.create_task(service.__aexit__(None, None, None))
        await asyncio.sleep(.01)
        assert not shutdown.done() and not navigation_sdk.actions[0].destroyed
        gate.set()
        await request
        await shutdown
        assert navigation_sdk.events == ['action_destroyed', 'observer_destroyed']
    asyncio.run(scenario())


def test_invalid_profile_and_transport_disable_commands(navigation_sdk, tmp_path):
    async def scenario():
        service = Navigation.from_config(navigation_sdk.connection, tmp_path / 'missing.toml')
        assert (await service.execute('arm')).error.code == 'navigation_disabled'
        assert not navigation_sdk.calls
    asyncio.run(scenario())


def test_duplicate_position_does_not_refresh_age(navigation_sdk):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            before = service.observations['GLOBAL_POSITION_INT']
            message = SimpleNamespace(message_name='GLOBAL_POSITION_INT', system_id=1, component_id=1,
                                      fields_json=json.dumps(before.fields))
            service._receive(message, time.monotonic() + 1, navigation_sdk.connection.generation)
            assert service.observations['GLOBAL_POSITION_INT'] is before
    asyncio.run(scenario())


def test_cancelling_shutdown_cannot_release_active_native_work(navigation_sdk):
    async def scenario():
        service = await navigation_sdk.service.__aenter__()
        await navigation_sdk.publish()
        gate = navigation_sdk.gates['arm'] = asyncio.Event()
        request = asyncio.create_task(service.execute('arm'))
        await until(lambda: navigation_sdk.calls)
        shutdown = asyncio.create_task(service.__aexit__(None, None, None))
        await asyncio.sleep(.005)
        shutdown.cancel()
        await asyncio.sleep(.005)
        assert not shutdown.done()
        assert not navigation_sdk.actions[0].destroyed
        gate.set()
        await request
        with pytest.raises(asyncio.CancelledError):
            await shutdown
        assert navigation_sdk.events == ['action_destroyed', 'observer_destroyed']
    asyncio.run(scenario())


def test_state_change_during_altitude_setup_prevents_takeoff(navigation_sdk):
    async def scenario():
        gate = navigation_sdk.gates['set_takeoff_altitude'] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish(armed=True)
            request = asyncio.create_task(service.execute('takeoff', 5))
            await until(lambda: navigation_sdk.calls)
            service.observations.pop('SYS_STATUS')
            gate.set()
            result = await request
            assert result.outcome == 'outcome_unknown'
            assert [name for name, args in navigation_sdk.calls] == ['set_takeoff_altitude']
    asyncio.run(scenario())


def test_clock_regression_blocks_new_actions(navigation_sdk):
    async def scenario():
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            message = SimpleNamespace(message_name='GLOBAL_POSITION_INT', system_id=1, component_id=1,
                                      fields_json=json.dumps({'time_boot_ms': 1}))
            service._receive(message, time.monotonic(), navigation_sdk.connection.generation)
            assert (await service.execute('arm')).error.code == 'navigation_blocked'
            assert not navigation_sdk.calls
    asyncio.run(scenario())


def test_cleanup_failure_returns_controlled_error(navigation_sdk):
    async def scenario():
        gate = navigation_sdk.gates['arm'] = asyncio.Event()
        async with navigation_sdk.service as service:
            await navigation_sdk.publish()
            request = asyncio.create_task(service.execute('arm'))
            await until(lambda: navigation_sdk.calls)

            def broken_destroy():
                raise RuntimeError('native cleanup failed')

            navigation_sdk.actions[0].destroy = broken_destroy
            gate.set()
            result = await request
            assert result.outcome == 'outcome_unknown'
            assert service._blocked
    asyncio.run(scenario())


def test_wildcard_profile_is_disabled(navigation_sdk):
    from pathlib import Path
    from mamba.connection import VehicleConfig

    async def scenario():
        navigation_sdk.connection.config = VehicleConfig('udpin://0.0.0.0:14540', 1)
        service = Navigation.from_config(navigation_sdk.connection,
            Path(__file__).resolve().parents[2] / 'config/navigation.sitl.toml')
        assert (await service.execute('arm')).error.code == 'navigation_disabled'
        assert not navigation_sdk.calls
    asyncio.run(scenario())
