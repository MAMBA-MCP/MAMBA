"""Guarded, acknowledgment-based native MAVSDK actions for isolated SITL."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import time
from typing import Literal
from uuid import uuid4

from mavsdk.asyncio.plugins.action import ActionAsync, ActionError, ActionResult
from mavsdk.plugins.mavlink_direct import MavlinkDirect
from pydantic import BaseModel

if __package__:
    from .connection import VehicleConnection, utc_now
    from .safety import (
        Action, ARMED, AUTOPILOT_COMPONENT, CommandPolicy, GUIDED, LAND, MESSAGES,
        NavigationProfile, Observation, RTL, SafetyRejection,
    )
else:
    from connection import VehicleConnection, utc_now
    from safety import (
        Action, ARMED, AUTOPILOT_COMPONENT, CommandPolicy, GUIDED, LAND, MESSAGES,
        NavigationProfile, Observation, RTL, SafetyRejection,
    )

LOGGER = logging.getLogger("mamba.navigation")
MONITOR_INTERVAL = .05


class CommandError(BaseModel):
    code: str
    message: str


class NavigationResult(BaseModel):
    command_id: str
    system_id: int | None
    action: Action
    reported_at: str
    outcome: Literal["accepted", "rejected", "failed", "outcome_unknown"]
    sdk_result: str | None = None
    error: CommandError | None = None


@dataclass
class Operation:
    command_id: str
    action: Action
    altitude_m: float | None
    generation: int
    started: float
    task: asyncio.Task | None = None
    abandoned: bool = False
    submitted: bool = False


class Navigation:
    """Own private update evidence and drain actions before destroying native handles."""

    def __init__(self, connection: VehicleConnection, profile: NavigationProfile | None,
                 disabled_reason: str = "Navigation was not configured"):
        self.connection = connection
        self.profile = profile
        self.disabled_reason = disabled_reason
        self.policy = CommandPolicy(profile) if profile else None
        self.observations: dict[str, Observation] = {}
        self._observer_generation: int | None = None
        self._monitor_task: asyncio.Task | None = None
        self._operation: Operation | None = None
        self._tasks: set[asyncio.Task] = set()
        self._closed = False
        self._blocked: str | None = None
        self._controlled = False
        self._expected_modes: set[int] = {GUIDED}
        self._destination_mode: int | None = None
        self._last_dispatch = float("-inf")

    @classmethod
    def from_config(cls, connection: VehicleConnection, path: Path) -> "Navigation":
        try:
            profile = NavigationProfile.load(path)
            if connection.config is not None:
                profile.validate_transport(connection.config.connection_url)
            return cls(connection, profile)
        except (OSError, ValueError, SafetyRejection) as exc:
            LOGGER.error("Navigation disabled: %s", exc)
            return cls(connection, None, f"Invalid navigation configuration: {exc}")

    async def __aenter__(self):
        if self.profile is not None:
            self._monitor_task = asyncio.create_task(self._monitor(), name="navigation-state")
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self._closed = True
        if self._operation is not None:
            self._operation.abandoned = True
        cleanup = asyncio.create_task(self._shutdown())
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
        await cleanup
        if cancelled:
            raise asyncio.CancelledError

    async def _shutdown(self):
        # Shielded action tasks own executor work, even after caller cancellation.
        await asyncio.gather(*list(self._tasks), return_exceptions=True)
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._monitor_task

    def _block(self, reason):
        if self._blocked is None:
            self._blocked = reason
            LOGGER.warning("Navigation blocked until operator reconciliation and restart: %s", reason)

    def _receive(self, message, received: float, generation: int):
        if (self._closed or generation != self._observer_generation
                or generation != self.connection.generation
                or self.connection.status.state != "connected"
                or self.connection.config is None
                or message.system_id != self.connection.config.system_id
                or message.component_id != AUTOPILOT_COMPONENT
                or message.message_name not in MESSAGES):
            return
        try:
            fields = json.loads(message.fields_json)
            if not isinstance(fields, dict):
                raise ValueError("Expected an object")
            # Duplicate/replayed position timestamps must not refresh position age.
            if message.message_name == "GLOBAL_POSITION_INT":
                previous = self.observations.get(message.message_name)
                boot = fields.get("time_boot_ms")
                if type(boot) is not int or boot < 0:
                    raise ValueError("Missing position boot timestamp")
                if previous is not None:
                    old_boot = previous.fields["time_boot_ms"]
                    if boot < old_boot:
                        self.observations.clear()
                        self._block("Autopilot clock restarted or position updates arrived out of order")
                        return
                    if boot == old_boot:
                        return
            self.observations[message.message_name] = Observation(fields, received, generation)
            if message.message_name == "HEARTBEAT" and self._controlled:
                base = fields.get("base_mode")
                mode = fields.get("custom_mode")
                if type(base) is int and base & ARMED:
                    if mode not in self._expected_modes:
                        self._block("Unexpected armed flight-mode change (possible manual override)")
                    elif mode == self._destination_mode:
                        self._expected_modes = {mode}
                        self._destination_mode = None
        except (TypeError, ValueError, KeyError) as exc:
            # A malformed update invalidates previous evidence of that topic.
            self.observations.pop(message.message_name, None)
            LOGGER.warning("Invalid navigation %s: %s", message.message_name, exc)

    async def _monitor(self):
        while True:
            connection = self.connection
            if connection.status.state != "connected" or connection.system is None:
                await asyncio.sleep(MONITOR_INTERVAL)
                continue
            generation, system = connection.generation, connection.system
            plugin = None
            handles = []
            loop = asyncio.get_running_loop()
            self.observations.clear()
            self._observer_generation = generation

            def callback(message, _user_data, observed_generation=generation):
                # Stamp native callback receipt before scheduling onto the MCP loop.
                received = time.monotonic()
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(self._receive, message, received, observed_generation)

            try:
                plugin = MavlinkDirect(system._system)
                for name in MESSAGES:
                    handles.append(plugin.subscribe_message(name, callback))
                while (connection.generation == generation
                       and connection.status.state == "connected"):
                    await asyncio.sleep(MONITOR_INTERVAL)
                if self._controlled or (self._operation and self._operation.submitted):
                    self._block("Connection changed after navigation control began")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._block(f"Command-state monitoring failed: {exc}")
                LOGGER.exception("Navigation observer failed")
                return
            finally:
                self._observer_generation = None
                self.observations.clear()
                if plugin is not None:
                    for handle in handles:
                        try:
                            plugin.unsubscribe_message(handle)
                        except Exception as exc:
                            self._block(f"State unsubscription failed: {exc}")
                            LOGGER.error("Navigation unsubscription failed: %s", exc)
                    try:
                        await asyncio.to_thread(plugin.destroy)
                    except Exception as exc:
                        self._block(f"State observer destruction failed: {exc}")
                        LOGGER.error("Navigation observer destruction failed: %s", exc)

    async def _target(self, generation):
        connection = self.connection
        system = connection.system
        if (self._closed or connection.config is None or system is None
                or connection.status.state != "connected"):
            raise SafetyRejection("not_connected", "Configured vehicle is unavailable")
        if connection.generation != generation:
            raise SafetyRejection("connection_changed", "Vehicle connection generation changed")
        self.profile.validate_transport(connection.config.connection_url)
        if (connection.status.system_id != connection.config.system_id
                or await system.get_system_id() != connection.config.system_id
                or not await system.is_connected() or not await system.has_autopilot()):
            raise SafetyRejection("invalid_target", "Configured autopilot is not connected")
        if connection.generation != generation or self._closed:
            raise SafetyRejection("connection_changed", "Vehicle changed during target validation")
        return system

    async def _guard(self, operation):
        if operation.abandoned:
            raise SafetyRejection("cancelled", "Caller stopped waiting; no further stages may run")
        if self._blocked:
            raise SafetyRejection("navigation_blocked", self._blocked)
        system = await self._target(operation.generation)
        state = self.policy.validate(
            operation.action, operation.altitude_m, self.observations,
            operation.generation, time.monotonic(),
        )
        # Recheck flags after any awaited target accessors.
        if operation.abandoned or self._blocked:
            raise SafetyRejection("navigation_blocked", self._blocked or "Request abandoned")
        return system, state

    def _result(self, op, outcome, code=None, message=None, sdk_result=None):
        result = NavigationResult(
            command_id=op.command_id, system_id=self.connection.status.system_id,
            action=op.action, reported_at=utc_now(), outcome=outcome, sdk_result=sdk_result,
            error=CommandError(code=code, message=message) if code else None,
        )
        LOGGER.info("command=%s vehicle=%s action=%s altitude_m=%s generation=%s "
                    "outcome=%s code=%s sdk_result=%s elapsed_ms=%.1f",
                    op.command_id, result.system_id, op.action, op.altitude_m, op.generation,
                    outcome, code, sdk_result, (time.monotonic() - op.started) * 1000)
        return result

    def _uncertain(self, op, message, sdk_result=None):
        self._block(message)
        return self._result(op, "outcome_unknown", "outcome_unknown", message, sdk_result)

    async def _run(self, op):
        plugin = None
        try:
            system, state = await self._guard(op)
            plugin = ActionAsync(system)
            if op.action == "takeoff":
                self._last_dispatch = time.monotonic()
                op.submitted = True
                await plugin.set_takeoff_altitude(op.altitude_m)
                _, state = await self._guard(op)
            self._controlled = True
            destination = {"land": LAND, "return_to_launch": RTL}.get(op.action, state.flight_mode)
            self._expected_modes = {state.flight_mode, destination}
            self._destination_mode = destination
            if not op.submitted:
                self._last_dispatch = time.monotonic()
            op.submitted = True
            LOGGER.info("command=%s dispatch=%s evidence=%s", op.command_id, op.action,
                        {name: {"generation": value.generation,
                                "received_monotonic": value.received_monotonic}
                         for name, value in self.observations.items()})
            await getattr(plugin, op.action)()
            await self._target(op.generation)
            if op.abandoned or self._blocked:
                return self._uncertain(op, self._blocked or "Command acknowledged after caller stopped waiting",
                                       "SUCCESS")
            return self._result(op, "accepted", sdk_result="SUCCESS")
        except SafetyRejection as exc:
            if op.submitted:
                return self._uncertain(op, str(exc))
            return self._result(op, "rejected", exc.code, str(exc))
        except ActionError as exc:
            if exc.result in {ActionResult.TIMEOUT, ActionResult.CONNECTION_ERROR, ActionResult.NO_SYSTEM}:
                return self._uncertain(op, f"MAVSDK {exc.origin}: {exc.result.name}", exc.result.name)
            outcome = "rejected" if exc.result.name.startswith("COMMAND_DENIED") or exc.result in {
                ActionResult.BUSY, ActionResult.PARAMETER_ERROR, ActionResult.INVALID_ARGUMENT,
                ActionResult.UNSUPPORTED,
            } else "failed"
            return self._result(op, outcome, "sdk_rejected" if outcome == "rejected" else "sdk_failed",
                                str(exc), exc.result.name)
        except Exception as exc:
            if op.submitted:
                return self._uncertain(op, f"Native command failed without a definitive result: {exc}")
            return self._result(op, "failed", "sdk_failed", str(exc))
        finally:
            if plugin is not None:
                await asyncio.to_thread(plugin.destroy)

    def _finished(self, task):
        self._tasks.discard(task)
        if self._operation is not None and self._operation.task is task:
            self._operation = None
        if not task.cancelled() and task.exception() is not None:
            self._block(f"Native operation cleanup failed: {task.exception()}")
            LOGGER.error("Navigation cleanup failed: %s", task.exception())

    async def execute(self, action: Action, altitude_m=None) -> NavigationResult:
        op = Operation(str(uuid4()), action, altitude_m, self.connection.generation, time.monotonic())
        if self.profile is None:
            return self._result(op, "rejected", "navigation_disabled", self.disabled_reason)
        if self._closed:
            return self._result(op, "rejected", "unavailable", "Navigation service is stopping")
        if self._operation is not None:
            return self._result(op, "rejected", "busy", "A native navigation operation is still running")
        if self._blocked:
            return self._result(op, "rejected", "navigation_blocked", self._blocked)
        try:
            async with asyncio.timeout(self.profile.command_timeout_s):
                await self._guard(op)
        except TimeoutError:
            return self._result(op, "rejected", "timeout", "Target validation deadline expired before submission")
        except SafetyRejection as exc:
            return self._result(op, "rejected", exc.code, str(exc))
        except Exception as exc:
            return self._result(op, "failed", "sdk_failed", f"Target validation failed: {exc}")
        # Target validation may yield; reserve only after rechecking the shared gate.
        if self._operation is not None:
            return self._result(op, "rejected", "busy", "Another command acquired the vehicle")
        if time.monotonic() - self._last_dispatch < self.profile.min_command_interval_s:
            return self._result(op, "rejected", "rate_limited", "Minimum command interval has not elapsed")
        self._operation = op
        op.task = asyncio.create_task(self._run(op), name=f"navigation-{op.command_id}")
        self._tasks.add(op.task)
        op.task.add_done_callback(self._finished)
        try:
            remaining = max(0, self.profile.command_timeout_s - (time.monotonic() - op.started))
            return await asyncio.wait_for(asyncio.shield(op.task), remaining)
        except TimeoutError:
            op.abandoned = True
            if not op.submitted:
                return self._result(op, "rejected", "timeout", "Deadline expired before native submission")
            return self._uncertain(op, "Acknowledgment deadline expired; native work may still execute")
        except asyncio.CancelledError:
            op.abandoned = True
            if op.submitted:
                self._uncertain(op, "Caller cancelled after native submission; outcome is unknown")
            raise
        except Exception as exc:
            if op.submitted:
                return self._uncertain(op, f"Native command or cleanup failed: {exc}")
            return self._result(op, "failed", "sdk_failed", str(exc))
