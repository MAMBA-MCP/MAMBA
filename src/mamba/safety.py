"""Deterministic, opt-in ArduCopter SITL command policy (MAMBA-3 / F3).

This simulation policy is not a reviewed hardware operating envelope. Raw
MAVLink update ages describe local receipt, not authenticated sensor age.
"""

from dataclasses import dataclass
from ipaddress import ip_address
import math
from pathlib import Path
import tomllib
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

Action = Literal["arm", "disarm", "takeoff", "land", "return_to_launch"]
AUTOPILOT_COMPONENT = 1
ARDUPILOT = 3
MULTICOPTERS = {2, 3, 4, 13, 14, 15, 29, 35}
ARMED = 128
GUIDED, RTL, LAND = 4, 6, 9
ON_GROUND, IN_AIR, TAKING_OFF, LANDING = 1, 2, 3, 4
# MAV_SYS_STATUS_SENSOR: gyro, accelerometer, compass, GPS; PREARM_CHECK.
CALIBRATION_AND_GPS = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 5)
PREARM_CHECK = 1 << 28
# EKF_STATUS_FLAGS: attitude, horizontal/vertical velocity, absolute XY/Z.
POSITION_ESTIMATE = 1 | 2 | 4 | 16 | 32
MESSAGES = (
    "HEARTBEAT", "EXTENDED_SYS_STATE", "SYS_STATUS", "GPS_RAW_INT",
    "GLOBAL_POSITION_INT", "HOME_POSITION", "EKF_STATUS_REPORT",
)


class SafetyRejection(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class NavigationProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)

    policy: Literal["arducopter_sitl_v1"]
    environment: Literal["sitl"]
    takeoff_min_altitude_m: float = Field(gt=0)
    takeoff_max_altitude_m: float = Field(gt=0)
    min_battery_percent: float = Field(ge=0, le=100)
    telemetry_max_age_s: float = Field(gt=0)
    min_command_interval_s: float = Field(gt=0)
    command_timeout_s: float = Field(gt=0)

    @model_validator(mode="after")
    def altitude_bounds(self):
        if self.takeoff_min_altitude_m > self.takeoff_max_altitude_m:
            raise ValueError("Minimum takeoff altitude exceeds maximum")
        return self

    @classmethod
    def load(cls, path: Path) -> "NavigationProfile":
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        if set(data) != {"navigation"}:
            raise ValueError("Navigation configuration requires only a [navigation] table")
        return cls.model_validate(data["navigation"])

    def validate_transport(self, url: str) -> None:
        parts = urlsplit(url)
        try:
            loopback = ip_address(parts.hostname or "").is_loopback
        except ValueError:
            loopback = False
        if parts.scheme not in {"udpin", "udpout", "tcpin", "tcpout"} or not loopback:
            raise SafetyRejection(
                "navigation_disabled", "SITL commands require a literal loopback network endpoint"
            )


@dataclass(frozen=True)
class Observation:
    fields: dict
    received_monotonic: float
    generation: int


@dataclass(frozen=True)
class CommandState:
    armed: bool
    landed_state: int
    flight_mode: int


class CommandPolicy:
    """Versioned transition rules; tool arguments cannot relax this policy."""

    def __init__(self, profile: NavigationProfile):
        self.profile = profile

    def frame(self, observations, name: str, generation: int, now: float, *, static=False):
        sample = observations.get(name)
        if sample is None or sample.generation != generation:
            raise SafetyRejection("missing_state", f"No {name} evidence in this connection")
        age = now - sample.received_monotonic
        if age < 0 or (not static and age > self.profile.telemetry_max_age_s):
            raise SafetyRejection("stale_state", f"{name} update is stale")
        return sample.fields

    @staticmethod
    def integer(fields, name, *, low=None, high=None):
        value = fields.get(name)
        if (type(value) is not int or (low is not None and value < low)
                or (high is not None and value > high)):
            raise SafetyRejection("unknown_state", f"Invalid or missing {name}")
        return value

    def state(self, observations, generation: int, now: float) -> CommandState:
        heartbeat = self.frame(observations, "HEARTBEAT", generation, now)
        if (self.integer(heartbeat, "autopilot", low=0, high=255) != ARDUPILOT
                or self.integer(heartbeat, "type", low=0, high=255) not in MULTICOPTERS):
            raise SafetyRejection("invalid_target", "An ArduPilot multicopter is required")
        armed = bool(self.integer(heartbeat, "base_mode", low=0, high=255) & ARMED)
        mode = self.integer(heartbeat, "custom_mode", low=0)
        extended = self.frame(observations, "EXTENDED_SYS_STATE", generation, now)
        landed = self.integer(extended, "landed_state", low=ON_GROUND, high=LANDING)
        if not armed and landed != ON_GROUND:
            raise SafetyRejection("inconsistent_state", "Disarmed vehicle is not reported on ground")
        return CommandState(armed, landed, mode)

    def position_ready(self, observations, generation, now):
        gps = self.frame(observations, "GPS_RAW_INT", generation, now)
        if self.integer(gps, "fix_type", low=0, high=8) < 3:
            raise SafetyRejection("unhealthy", "A 3D GPS fix is required")
        position = self.frame(observations, "GLOBAL_POSITION_INT", generation, now)
        self.integer(position, "lat", low=-900_000_000, high=900_000_000)
        self.integer(position, "lon", low=-1_800_000_000, high=1_800_000_000)
        self.integer(position, "alt")
        self.integer(position, "relative_alt")
        estimator = self.frame(observations, "EKF_STATUS_REPORT", generation, now)
        flags = self.integer(estimator, "flags", low=0)
        if flags & POSITION_ESTIMATE != POSITION_ESTIMATE or flags & 128:
            raise SafetyRejection("unhealthy", "A healthy absolute position estimate is required")
        # Home is static evidence within a connection, not a periodically sampled sensor.
        home = self.frame(observations, "HOME_POSITION", generation, now, static=True)
        self.integer(home, "latitude", low=-900_000_000, high=900_000_000)
        self.integer(home, "longitude", low=-1_800_000_000, high=1_800_000_000)
        self.integer(home, "altitude")

    def validate(self, action: Action, altitude_m, observations, generation, now) -> CommandState:
        if action not in {"arm", "disarm", "takeoff", "land", "return_to_launch"}:
            raise SafetyRejection("invalid_parameters", "Unsupported navigation action")
        if action == "takeoff":
            if (type(altitude_m) not in {int, float}
                    or not self.profile.takeoff_min_altitude_m <= altitude_m
                    <= self.profile.takeoff_max_altitude_m or not math.isfinite(altitude_m)):
                raise SafetyRejection("invalid_parameters", "Takeoff altitude is outside the SITL profile")
        elif altitude_m is not None:
            raise SafetyRejection("invalid_parameters", "This action does not accept an altitude")
        state = self.state(observations, generation, now)
        permitted = {
            "arm": not state.armed and state.landed_state == ON_GROUND and state.flight_mode == GUIDED,
            "disarm": state.armed and state.landed_state == ON_GROUND,
            "takeoff": state.armed and state.landed_state == ON_GROUND and state.flight_mode == GUIDED,
            "land": state.armed and state.landed_state in {IN_AIR, TAKING_OFF},
            "return_to_launch": state.armed and state.landed_state == IN_AIR
                and state.flight_mode != LAND,
        }
        if not permitted[action]:
            raise SafetyRejection("invalid_state", f"Observed vehicle state does not permit {action}")
        if action in {"arm", "takeoff", "return_to_launch"}:
            heartbeat = self.frame(observations, "HEARTBEAT", generation, now)
            if heartbeat.get("system_status") not in {3, 4}:
                raise SafetyRejection("unhealthy", "Autopilot is not in standby or active state")
            self.position_ready(observations, generation, now)
        if action in {"arm", "takeoff"}:
            status = self.frame(observations, "SYS_STATUS", generation, now)
            required = CALIBRATION_AND_GPS | (PREARM_CHECK if action == "arm" else 0)
            for field in ("onboard_control_sensors_present", "onboard_control_sensors_enabled",
                          "onboard_control_sensors_health"):
                if self.integer(status, field, low=0) & required != required:
                    raise SafetyRejection("unhealthy", "Calibration, GPS or pre-arm checks are not healthy")
            battery = self.integer(status, "battery_remaining", low=0, high=100)
            if battery < self.profile.min_battery_percent:
                raise SafetyRejection("unhealthy", "Battery is below the launch threshold")
        return state
