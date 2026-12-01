"""Flight-state retrieval stays on-demand, bounded and independent of command guards."""

import asyncio

import pytest

from mamba import vehicle_data


def test_flight_state_false_values_enums_and_cleanup(data_sdk):
    async def scenario():
        async with vehicle_data.VehicleData(data_sdk.connection) as data:
            result = await data.telemetry(['flight_state', 'battery'])
            assert result.errors == {}
            assert result.readings.flight_state.data.model_dump() == {
                'armed': False, 'in_air': False, 'landed_state': 'ON_GROUND', 'flight_mode': 'HOLD',
            }
            assert all(p.destroyed and not p.active for p in data_sdk.telemetry_plugins)
    asyncio.run(scenario())


@pytest.mark.parametrize('failure', ['timeout', 'error', 'empty', 'cancel'])
def test_flight_state_failure_closes_all_subscriptions(data_sdk, monkeypatch, failure):
    monkeypatch.setattr(vehicle_data, 'REQUEST_TIMEOUT', .03)

    async def scenario():
        if failure in {'timeout', 'cancel'}:
            data_sdk.gates['in_air'] = asyncio.Event()
        elif failure == 'error':
            data_sdk.errors['in_air'] = RuntimeError('native failure')
        else:
            data_sdk.empty.add('in_air')
        async with vehicle_data.VehicleData(data_sdk.connection) as data:
            request = asyncio.create_task(data.telemetry(['flight_state', 'battery']))
            if failure == 'cancel':
                async with asyncio.timeout(1):
                    while not data_sdk.reads['in_air']:
                        await asyncio.sleep(.001)
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
            else:
                result = await request
                assert set(result.errors) == {'flight_state'}
                assert result.readings.battery is not None
            assert all(p.destroyed and not p.active for p in data_sdk.telemetry_plugins)
    asyncio.run(scenario())
