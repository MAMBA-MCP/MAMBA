"""MAMBA-34: deterministic SITL profile, source-age and transition decisions."""

from copy import deepcopy
from dataclasses import replace

import pytest
from pydantic import ValidationError

from mamba.safety import CommandPolicy, NavigationProfile, Observation, SafetyRejection


def samples(fields):
    return {name: Observation(deepcopy(value), 100.0, 2) for name, value in fields.items()}


@pytest.mark.parametrize('url', ['udpin://127.0.0.1:14540', 'tcpout://127.0.0.2:5760'])
def test_loopback_transport(navigation_profile, url):
    navigation_profile.validate_transport(url)


@pytest.mark.parametrize('url', ['udpin://0.0.0.0:14540', 'udpout://192.168.1.2:14550',
                               'tcpout://localhost:5760', 'serial:///dev/ttyUSB0:57600'])
def test_other_transports_rejected(navigation_profile, url):
    with pytest.raises(SafetyRejection, match='literal loopback'):
        navigation_profile.validate_transport(url)


@pytest.mark.parametrize('changes', [
    {'environment': 'hardware'}, {'policy': 'unknown'}, {'extra': True},
    {'takeoff_min_altitude_m': True}, {'takeoff_max_altitude_m': float('nan')},
    {'takeoff_min_altitude_m': 11}, {'min_battery_percent': 101},
    {'telemetry_max_age_s': 0}, {'command_timeout_s': -1}, {'min_command_interval_s': '1'},
])
def test_profile_validation(navigation_profile, changes):
    with pytest.raises(ValidationError):
        NavigationProfile.model_validate({**navigation_profile.model_dump(), **changes})


@pytest.mark.parametrize('body', ['', '[vehicle]\nsystem_id = 1', '[navigation]\npolicy = "x"',
                                '[navigation]\nfoo = true\n[other]\nbar = 1'])
def test_config_schema(tmp_path, body):
    path = tmp_path / 'navigation.toml'
    path.write_text(body)
    with pytest.raises(ValueError):
        NavigationProfile.load(path)


@pytest.mark.parametrize('action,armed,landed,mode,altitude', [
    ('arm', False, 1, 4, None), ('disarm', True, 1, 4, None),
    ('takeoff', True, 1, 4, 1.0), ('takeoff', True, 1, 4, 10.0),
    ('land', True, 2, 4, None), ('land', True, 3, 4, None),
    ('land', True, 2, 6, None), ('return_to_launch', True, 2, 4, None),
])
def test_allowed_transitions(navigation_profile, navigation_fields, action, armed, landed, mode, altitude):
    navigation_fields['HEARTBEAT'].update(base_mode=128 if armed else 0, custom_mode=mode)
    navigation_fields['EXTENDED_SYS_STATE']['landed_state'] = landed
    CommandPolicy(navigation_profile).validate(action, altitude, samples(navigation_fields), 2, 101)


@pytest.mark.parametrize('action,armed,landed,mode,altitude', [
    ('arm', True, 1, 4, None), ('arm', False, 1, 0, None),
    ('disarm', True, 2, 4, None), ('takeoff', False, 1, 4, 5),
    ('takeoff', True, 2, 4, 5), ('land', False, 1, 4, None),
    ('return_to_launch', True, 1, 4, None), ('return_to_launch', True, 4, 9, None),
])
def test_invalid_transitions(navigation_profile, navigation_fields, action, armed, landed, mode, altitude):
    navigation_fields['HEARTBEAT'].update(base_mode=128 if armed else 0, custom_mode=mode)
    navigation_fields['EXTENDED_SYS_STATE']['landed_state'] = landed
    with pytest.raises(SafetyRejection):
        CommandPolicy(navigation_profile).validate(action, altitude, samples(navigation_fields), 2, 101)


@pytest.mark.parametrize('altitude', [None, True, '5', 0, .999, 10.001, 10**1000, float('inf'), float('nan')])
def test_bad_heights(navigation_profile, navigation_fields, altitude):
    with pytest.raises(SafetyRejection, match='altitude'):
        CommandPolicy(navigation_profile).validate('takeoff', altitude, samples(navigation_fields), 2, 101)


@pytest.mark.parametrize('topic', ['HEARTBEAT', 'EXTENDED_SYS_STATE', 'SYS_STATUS', 'GPS_RAW_INT',
                                  'GLOBAL_POSITION_INT', 'EKF_STATUS_REPORT'])
def test_stale_required_topic_despite_fresh_heartbeat(navigation_profile, navigation_fields, topic):
    observations = samples(navigation_fields)
    observations[topic] = replace(observations[topic], received_monotonic=97)
    with pytest.raises(SafetyRejection, match='stale'):
        CommandPolicy(navigation_profile).validate('arm', None, observations, 2, 101)


@pytest.mark.parametrize('topic', ['SYS_STATUS', 'HOME_POSITION', 'EKF_STATUS_REPORT'])
def test_missing_or_other_generation(navigation_profile, navigation_fields, topic):
    observations = samples(navigation_fields)
    observations[topic] = replace(observations[topic], generation=1)
    with pytest.raises(SafetyRejection, match='this connection'):
        CommandPolicy(navigation_profile).validate('arm', None, observations, 2, 101)


@pytest.mark.parametrize('topic,field,value', [
    ('HEARTBEAT', 'autopilot', 12), ('HEARTBEAT', 'type', 1),
    ('HEARTBEAT', 'system_status', 5), ('EXTENDED_SYS_STATE', 'landed_state', 0),
    ('SYS_STATUS', 'onboard_control_sensors_health', 0), ('SYS_STATUS', 'battery_remaining', -1),
    ('SYS_STATUS', 'battery_remaining', 19), ('GPS_RAW_INT', 'fix_type', 2),
    ('EKF_STATUS_REPORT', 'flags', 0), ('GLOBAL_POSITION_INT', 'lat', None),
    ('HOME_POSITION', 'longitude', True),
])
def test_unhealthy_or_unknown_state(navigation_profile, navigation_fields, topic, field, value):
    navigation_fields[topic][field] = value
    with pytest.raises(SafetyRejection):
        CommandPolicy(navigation_profile).validate('arm', None, samples(navigation_fields), 2, 101)


def test_takeoff_ignores_prearm_only_flag(navigation_profile, navigation_fields):
    from mamba.safety import PREARM_CHECK
    navigation_fields['HEARTBEAT']['base_mode'] = 128
    navigation_fields['SYS_STATUS']['onboard_control_sensors_health'] &= ~PREARM_CHECK
    CommandPolicy(navigation_profile).validate('takeoff', 5, samples(navigation_fields), 2, 101)


@pytest.mark.parametrize('action,landed', [('disarm', 1), ('land', 2)])
def test_recovery_actions_need_no_launch_health(navigation_profile, navigation_fields, action, landed):
    navigation_fields['HEARTBEAT'].update(base_mode=128, system_status=5)
    navigation_fields['EXTENDED_SYS_STATE']['landed_state'] = landed
    observations = {name: sample for name, sample in samples(navigation_fields).items()
                    if name in {'HEARTBEAT', 'EXTENDED_SYS_STATE'}}
    CommandPolicy(navigation_profile).validate(action, None, observations, 2, 101)


def test_home_static_only_within_generation(navigation_profile, navigation_fields):
    observations = samples(navigation_fields)
    observations['HOME_POSITION'] = replace(observations['HOME_POSITION'], received_monotonic=0)
    CommandPolicy(navigation_profile).validate('arm', None, observations, 2, 101)
