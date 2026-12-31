"""Mower protocol: pure functions only, no networking.

Observed frame format:   55 AA LL TT CC [mower id, 6 bytes] [data] CS
  LL = number of bytes from TT to the end of data, TT = type, CC = code,
  CS = sum of all previous bytes, modulo 256.
State codes and command codes come from nathanmarlor/cloudhawk-mower (MIT).
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime

HEAD = b"\x55\xaa"

TYPE_ROBOT = 0x00  # messages to and from the mower
TYPE_LOGIN = 0x01
TYPE_SESSION = 0x02
TYPE_PING = 0x03
TYPE_LOGIN_REPLY = 0x10
TYPE_PING_REPLY = 0x30

GET_FIRMWARE = 0x01
GET_HEALTH = 0x18
GET_BATTERY = 0x83
NOTIFY_STATE = 0x81

GET_DAYS, SET_DAYS = 0x11, 0x12  # one bit per day, Sunday = bit 0
GET_SCHEDULE, SET_SCHEDULE = 0x70, 0x71  # 7 days x 2 periods x 4 bytes
SET_DATE, SET_TIME = 0x1A, 0x1C
GET_EDGE, SET_EDGE = 0x07, 0x08  # cut the edge at every start, 1 = on
GET_RAIN, SET_RAIN = 0x20, 0x21  # the mower's own rain sensor, 1 = on
GET_ERRORS = 0x15  # newest first: date, time and error code
GET_MOWS = 0x16  # newest first: start and end of each run

START = 0x05  # honours the schedule stored in the mower
HOME = 0x06
STOP = 0x29

# The ONLY read requests this integration can send to the mower.
READ_ONLY = frozenset(
    {
        GET_FIRMWARE, GET_HEALTH, GET_BATTERY, GET_DAYS, GET_SCHEDULE,
        GET_EDGE, GET_RAIN, GET_ERRORS, GET_MOWS,
    }
)
COMMANDS = frozenset({START, HOME, STOP})

EMPTY_SCHEDULE = bytes(56)
NO_DAYS = b"\x00"

STATES = {
    0x00: "running", 0x01: "returning_home", 0x02: "outside_boundary",
    0x03: "no_signal", 0x04: "lifted", 0x05: "tilted", 0x06: "stuck",
    0x07: "low_battery", 0x08: "waiting", 0x09: "spare_time",
    0x0A: "close_cover", 0x0B: "charging", 0x0C: "cutting", 0x0D: "trapped",
    0x0E: "standby", 0x0F: "manual_operation", 0x10: "turned_over",
    0x11: "m1_brake", 0x12: "m2_brake", 0x37: "high_temperature",
    0x38: "instant_mowing", 0x39: "pause_mode",
}
STATE_UNKNOWN_CODE = "unknown_code"

# These are not the state codes above: the same number means something else.
ERRORS = {
    0x01: "low_battery", 0x02: "no_signal", 0x03: "outside_boundary",
    0x04: "stuck", 0x05: "tilted", 0x06: "lifted", 0x07: "m1_brake",
    0x08: "m2_brake", 0x09: "turned_over", 0x18: "trapped",
}


def build(kind: int, code: int, content: bytes = b"") -> bytes:
    body = HEAD + bytes([2 + len(content), kind, code]) + content
    return body + bytes([sum(body) & 0xFF])


def read_request(robot_id: bytes, code: int) -> bytes:
    """Read request. Refuses any other code."""
    if code not in READ_ONLY:
        raise ValueError(f"code 0x{code:02x} is not an allowed read")
    return build(TYPE_ROBOT, code, robot_id)


def command_request(robot_id: bytes, code: int) -> bytes:
    """Command. Refuses anything but Start, Stop and Home."""
    if code not in COMMANDS:
        raise ValueError(f"code 0x{code:02x} is not an allowed command")
    return build(TYPE_ROBOT, code, robot_id)


def today_window(start: datetime, end: datetime) -> tuple[bytes, bytes]:
    """Schedule with a single period, today. Written twice, as the app does."""
    if start.date() != end.date() or start >= end:
        raise ValueError("the window must start and end on the same day")
    day = start.isoweekday() % 7  # Sunday = 0
    period = bytes([start.hour, start.minute, end.hour, end.minute])
    schedule = bytearray(EMPTY_SCHEDULE)
    schedule[day * 8 : day * 8 + 8] = period * 2
    return bytes(schedule), bytes([1 << day])


def set_schedule(robot_id: bytes, schedule: bytes) -> bytes:
    if len(schedule) != 56:
        raise ValueError("the schedule must be 56 bytes long")
    return build(TYPE_ROBOT, SET_SCHEDULE, robot_id + schedule)


def set_days(robot_id: bytes, days: bytes) -> bytes:
    if len(days) != 1 or days[0] > 0x7F:
        raise ValueError("invalid days")
    return build(TYPE_ROBOT, SET_DAYS, robot_id + days)


# The on/off settings that can be changed: read code -> write code.
SETTINGS = {GET_EDGE: SET_EDGE, GET_RAIN: SET_RAIN}


def set_setting(robot_id: bytes, code: int, on: bool) -> bytes:
    """Turn on or off the setting that is read with this code."""
    return build(TYPE_ROBOT, SETTINGS[code], robot_id + bytes([on]))


def set_date(robot_id: bytes, now: datetime) -> bytes:
    content = now.year.to_bytes(2, "big") + bytes([now.month, now.day])
    return build(TYPE_ROBOT, SET_DATE, robot_id + content)


def set_time(robot_id: bytes, now: datetime) -> bytes:
    return build(TYPE_ROBOT, SET_TIME, robot_id + bytes([now.hour, now.minute]))


PING = build(TYPE_PING, 0x02)


@dataclass(frozen=True)
class Frame:
    kind: int
    code: int
    content: bytes


def split_frames(buffer: bytearray) -> list[Frame]:
    """Extract complete frames, leaving a partial one in the buffer."""
    frames: list[Frame] = []
    while True:
        start = buffer.find(HEAD)
        if start < 0:
            # keep a trailing 55: it may be the start of the next frame
            del buffer[: len(buffer) - (1 if buffer[-1:] == b"\x55" else 0)]
            return frames
        del buffer[:start]
        if len(buffer) < 3:
            return frames
        end = 3 + buffer[2] + 1
        if buffer[2] < 2:
            del buffer[:2]
            continue
        if len(buffer) < end:
            return frames
        raw = bytes(buffer[:end])
        if sum(raw[:-1]) & 0xFF != raw[-1]:
            del buffer[:2]
            continue
        frames.append(Frame(raw[3], raw[4], raw[5:-1]))
        del buffer[:end]


def parse_login(text: str) -> bytes:
    """Check that the access code is one valid login frame."""
    raw = bytes.fromhex("".join(text.split()))
    buffer = bytearray(raw)
    frames = split_frames(buffer)
    if len(frames) != 1 or buffer or frames[0].kind != TYPE_LOGIN:
        raise ValueError("invalid access code")
    if build(frames[0].kind, frames[0].code, frames[0].content) != raw:
        raise ValueError("invalid access code")
    return raw


def parse_robot_id(text: str) -> bytes:
    raw = bytes.fromhex("".join(text.replace(":", "").split()))
    if len(raw) != 6:
        raise ValueError("the mower id must be 6 bytes long")
    return raw


@dataclass
class RobotData:
    state: str | None = None
    battery: int | None = None
    charging: bool | None = None
    voltage: float | None = None
    work_hours: float | None = None
    firmware: str | None = None
    edge_cut: bool | None = None
    rain_sensor: bool | None = None
    # times of the mower's own clock, which has no time zone
    last_error: str | None = None
    last_error_code: int | None = None
    last_error_at: datetime | None = None
    last_mow_start: datetime | None = None
    last_mow_end: datetime | None = None


def _moments(content: bytes, size: int) -> list[tuple[datetime, bytes]]:
    """Records made of year (2 bytes), month, day, hour, minute and extra bytes."""
    found = []
    for i in range(0, len(content) - size + 1, size):
        r = content[i : i + size]
        with contextlib.suppress(ValueError):  # empty record
            found.append((datetime(int.from_bytes(r[:2], "big"), *r[2:6]), r[6:]))
    return found


def _read_errors(data: RobotData, content: bytes) -> None:
    records = _moments(content, 7)
    if not records:
        return
    data.last_error_at, extra = max(records, key=lambda r: r[0])
    data.last_error_code = extra[0]
    data.last_error = ERRORS.get(extra[0], STATE_UNKNOWN_CODE)


def _read_mows(data: RobotData, content: bytes) -> None:
    times = [when for when, _ in _moments(content, 6)]
    if not times:
        return
    data.last_mow_start = times[0]
    # an end before the start belongs to an older run: this one is not over
    ended = len(times) > 1 and times[1] >= times[0]
    data.last_mow_end = times[1] if ended else None


def apply(data: RobotData, robot_id: bytes, frame: Frame) -> bool:
    """Update the data. True if the frame really comes from this mower."""
    if frame.kind != TYPE_ROBOT or frame.content[:6] != robot_id:
        return False
    c = frame.content[6:]
    if frame.code == NOTIFY_STATE and len(c) >= 1:
        data.state = STATES.get(c[0], STATE_UNKNOWN_CODE)
    elif frame.code == GET_BATTERY and len(c) >= 4:
        data.charging = c[0] == 1
        data.voltage = int.from_bytes(c[1:3], "big") / 10
        data.battery = c[3] if c[3] <= 100 else None
    elif frame.code == GET_HEALTH and len(c) >= 3:
        data.work_hours = round(int.from_bytes(c[:2], "big") + c[2] / 60, 1)
    elif frame.code == GET_FIRMWARE and c:
        data.firmware = c.decode("ascii", "ignore").strip("\x00 ")
    elif frame.code == GET_EDGE and c:
        data.edge_cut = c[0] == 1
    elif frame.code == GET_RAIN and c:
        data.rain_sensor = c[0] == 1
    elif frame.code == GET_ERRORS:
        _read_errors(data, c)
    elif frame.code == GET_MOWS:
        _read_mows(data, c)
    return True
