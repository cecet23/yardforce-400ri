"""Connection to the mower's cloud server."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
from datetime import datetime, timedelta
import logging
import time

from .protocol import (
    EMPTY_SCHEDULE, GET_BATTERY, GET_DAYS, GET_EDGE, GET_ERRORS, GET_FIRMWARE,
    GET_HEALTH, GET_MOWS, GET_RAIN, GET_SCHEDULE, HOME, NO_DAYS, PING, START, STOP,
    TYPE_LOGIN_REPLY, TYPE_ROBOT, TYPE_SESSION, Frame, RobotData, apply, build,
    command_request, read_request, set_date, set_days, set_schedule, set_setting,
    set_time, split_frames, today_window,
)

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 15
PING_EVERY = 40  # same as the app
BATTERY_EVERY = 300
HEALTH_EVERY = 3600  # also rain sensor and records
PAUSE = 1  # seconds between two reads
SILENCE_LIMIT = 120  # nothing from the server: reconnect
ROBOT_LIMIT = 660  # nothing from the mower: unavailable
RETRY_MIN, RETRY_MAX = 30, 900
CONFIRM_LIMIT = 10  # how long to wait for a command to be confirmed
MOWING_TIME = timedelta(hours=4, minutes=30)  # can be changed from HA
SHORTEST = timedelta(minutes=10)
SETTLE = 3  # seconds between Stop and the next command
ENOUGH_BATTERY = 30  # below this, let the mower go home


class LoginRefused(Exception):
    """The server refused the access code."""


class StartNotAllowed(Exception):
    """Start requested while the safety switch is off."""


class TooLate(Exception):
    """Too close to midnight."""


class ScheduleMismatch(Exception):
    """The mower did not store the requested schedule."""


class SettingMismatch(Exception):
    """The mower did not store the requested setting."""


async def _no_save(until: datetime | None) -> None:
    """Used by the config flow, which never starts the mower."""


class RobotClient:
    def __init__(
        self,
        host: str,
        port: int,
        robot_id: bytes,
        login: bytes,
        now: Callable[[], datetime] = datetime.now,
        save: Callable[[datetime | None], Awaitable[None]] = _no_save,
        warn: Callable[[bool], None] = lambda problem: None,
        until: datetime | None = None,
    ) -> None:
        self._host, self._port = host, port
        self._id, self._login = robot_id, login
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._buffer = bytearray()
        self._last_robot: float | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._now, self._save, self._warn = now, save, warn
        self.until = until  # end of the window we wrote, None if there is none
        self._waiting: dict[int, asyncio.Future[bytes]] = {}
        self._command_lock = asyncio.Lock()
        self._ping = PING
        self._start_allowed = False  # always off after a restart
        self.mowing_time = MOWING_TIME
        self.data = RobotData()
        self._just_docked = False

    @property
    def available(self) -> bool:
        return (
            self._writer is not None
            and self._last_robot is not None
            and time.monotonic() - self._last_robot < ROBOT_LIMIT
        )

    @property
    def start_allowed(self) -> bool:
        return self._start_allowed

    @start_allowed.setter
    def start_allowed(self, value: bool) -> None:
        self._start_allowed = value
        self._notify()

    async def _ask(self, request: bytes) -> bytes:
        """Send a request exactly once and return the answer."""
        code = request[4]
        answer = asyncio.get_running_loop().create_future()
        self._waiting[code] = answer
        try:
            await self._send(request)
            async with asyncio.timeout(CONFIRM_LIMIT):
                return await answer
        finally:
            self._waiting.pop(code, None)

    async def _write_schedule(self, schedule: bytes, days: bytes) -> None:
        """Write the schedule and read it back to check it."""
        await self._ask(set_schedule(self._id, schedule))
        await self._ask(set_days(self._id, days))
        if (
            await self._ask(read_request(self._id, GET_SCHEDULE)) != schedule
            or await self._ask(read_request(self._id, GET_DAYS)) != days
        ):
            raise ScheduleMismatch

    async def _set_until(self, until: datetime | None) -> None:
        self.until = until
        await self._save(until)
        self._notify()

    async def _clear(self) -> None:
        """Remove the window we wrote. If that fails, the main loop retries."""
        if self.until is None:
            return
        try:
            await self._write_schedule(EMPTY_SCHEDULE, NO_DAYS)
        except (OSError, TimeoutError, ScheduleMismatch) as err:
            _LOGGER.warning("Mowing window not cleared from the mower yet: %s", repr(err))
            # treat it as expired: it must be cleared as soon as possible
            await self._set_until(min(self.until, self._now()))
            self._warn(True)
            return
        await self._set_until(None)
        self._warn(False)

    async def start(self) -> None:
        """Write a window for today only, then send Start."""
        async with self._command_lock:
            if not self._start_allowed:
                raise StartNotAllowed
            self.start_allowed = False  # the permission is valid for one attempt
            now = self._now()
            begin = now.replace(second=0, microsecond=0)
            end = min(begin + self.mowing_time, begin.replace(hour=23, minute=59))
            if end - begin < SHORTEST:
                raise TooLate
            if begin.hour or begin.minute:
                begin -= timedelta(minutes=1)  # the mower's clock has no seconds
            schedule, days = today_window(begin, end)
            # saved BEFORE writing: if HA stops here, it still clears it later
            await self._set_until(end)
            try:
                await self._stop_returning()
                await self._ask(set_date(self._id, now))
                await self._ask(set_time(self._id, now))
                await self._write_schedule(schedule, days)
                await self._ask(command_request(self._id, START))
            except BaseException:
                # Start may have arrived anyway: call the mower back
                with contextlib.suppress(OSError, TimeoutError):
                    await self._ask(command_request(self._id, HOME))
                await self._clear()
                raise

    async def _stop_returning(self) -> None:
        """While going home the mower confirms Start but ignores it: stop it first."""
        if (
            self.data.state == "returning_home"
            and (self.data.battery or 0) >= ENOUGH_BATTERY
        ):
            with contextlib.suppress(TimeoutError):  # models without Stop
                await self._ask(command_request(self._id, STOP))
            await asyncio.sleep(SETTLE)

    async def finish(self, code: int) -> None:
        """Home or Stop, then remove the window even if the command fails."""
        request = command_request(self._id, code)
        async with self._command_lock:
            try:
                await self._ask(request)
            finally:
                await self._clear()

    async def change_setting(self, code: int, on: bool) -> None:
        """Turn a setting stored in the mower on or off, and check it."""
        async with self._command_lock:
            with contextlib.suppress(TimeoutError):  # what counts is the check
                await self._ask(set_setting(self._id, code, on))
            answer = await self._ask(read_request(self._id, code))
            if answer[:1] != bytes([on]):
                raise SettingMismatch

    async def _finish_if_expired(self) -> None:
        if self.until is None or self._now() < self.until:
            return
        try:
            await self.finish(HOME)
        except TimeoutError:
            _LOGGER.warning("End of mowing: the Home command was not confirmed")

    def add_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            callback()

    async def _send(self, *frames: bytes) -> None:
        if self._writer is None:
            raise ConnectionError("not connected")
        self._writer.write(b"".join(frames))
        async with asyncio.timeout(TIMEOUT):
            await self._writer.drain()

    async def _receive(self) -> list[Frame]:
        assert self._reader is not None
        chunk = await self._reader.read(4096)
        if not chunk:
            raise ConnectionError("connection closed by the server")
        self._buffer += chunk
        frames = split_frames(self._buffer)
        for frame in frames:
            shown = frame.content
            if frame.kind in (TYPE_ROBOT, TYPE_SESSION, 0x20):
                shown = shown[6:]  # never log the mower id
            _LOGGER.debug("rx %02x %02x %s", frame.kind, frame.code, shown.hex())
            self._process(frame)
        return frames

    def _process(self, frame: Frame) -> None:
        """Update the data and hand the answer to whoever is waiting for it."""
        before = self.data.state
        if apply(self.data, self._id, frame):
            if self.data.state == "charging" != before:
                self._just_docked = True  # there is a new run to read
            self._last_robot = time.monotonic()
            answer = self._waiting.get(frame.code)
            if answer is not None and not answer.done():
                answer.set_result(frame.content[6:])

    async def connect(self) -> None:
        """Connect and log in, with the same first steps as the app."""
        await self.close()
        self._buffer.clear()
        try:
            async with asyncio.timeout(TIMEOUT):
                self._reader, self._writer = await asyncio.open_connection(
                    self._host, self._port
                )
                await self._send(PING, self._login)
                accepted = None
                while accepted is None:
                    for frame in await self._receive():
                        if frame.kind == TYPE_LOGIN_REPLY:
                            accepted = frame.content[:1] == b"\x01"
            if not accepted:
                raise LoginRefused
            await self._send(
                build(TYPE_SESSION, 0x03, self._id),
                build(TYPE_SESSION, 0x01, self._id),
                read_request(self._id, GET_FIRMWARE),
            )
        except BaseException:
            await self.close()
            raise

    async def _keep_asking(self) -> None:
        next_battery = next_health = 0.0
        while True:
            now = time.monotonic()
            await self._finish_if_expired()
            if now >= next_battery:
                await self._send(read_request(self._id, GET_BATTERY))
                next_battery = now + BATTERY_EVERY
            if now >= next_health or self._just_docked:
                self._just_docked = False
                for code in (GET_HEALTH, GET_EDGE, GET_RAIN, GET_ERRORS, GET_MOWS):
                    await asyncio.sleep(PAUSE)
                    await self._send(read_request(self._id, code))
                next_health = now + HEALTH_EVERY
            await asyncio.sleep(PING_EVERY)
            if self._ping:
                await self._send(self._ping)
            self._notify()  # also refreshes availability

    async def _keep_reading(self) -> None:
        while True:
            async with asyncio.timeout(SILENCE_LIMIT):
                await self._receive()
            self._notify()

    async def _session(self) -> None:
        tasks = {
            asyncio.create_task(self._keep_reading()),
            asyncio.create_task(self._keep_asking()),
        }
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self) -> None:
        """Keep the connection alive until cancelled."""
        delay = RETRY_MIN
        try:
            while True:
                try:
                    if self._writer is None:
                        await self.connect()
                    started = time.monotonic()
                    try:
                        await self._session()
                    finally:
                        if time.monotonic() - started > RETRY_MAX:
                            delay = RETRY_MIN
                except LoginRefused:
                    _LOGGER.error("Login refused: a new access code is needed. Stopping")
                    return
                except (OSError, TimeoutError) as err:
                    _LOGGER.info("Disconnected (%s), retrying in %s s", err, delay)
                await self.close()
                self._notify()
                await asyncio.sleep(delay)
                delay = min(delay * 2, RETRY_MAX)
        finally:
            await self.close()
            self._notify()

    async def close(self) -> None:
        writer, self._writer, self._reader = self._writer, None, None
        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                async with asyncio.timeout(5):
                    await writer.wait_closed()
