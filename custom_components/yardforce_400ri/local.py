"""Local server: the mower connects to Home Assistant instead of the cloud.

At power-on the mower asks a fixed address (the directory) where its server is:
    mower -> directory   01 00 [mower id]
    directory -> mower   10 00 [IPv4, 4 bytes] [port, 2 bytes]
Then it connects there and introduces itself:
    mower -> server      01 01 [mower id] [module version]
    server -> mower      10 01 01
    mower -> server      03 01          every 90 seconds
    server -> mower      30 01 5a
From there on, commands and answers are the same frames used through the cloud.
"""

from __future__ import annotations

import asyncio
from collections import deque
import contextlib
import ipaddress
import logging
import time

from .client import (
    CONFIRM_LIMIT, RETRY_MAX, RETRY_MIN, SILENCE_LIMIT, TIMEOUT, RobotClient,
)
from .protocol import (
    GET_FIRMWARE, TYPE_LOGIN, TYPE_LOGIN_REPLY, TYPE_PING, TYPE_PING_REPLY,
    TYPE_ROBOT, Frame, build, read_request, split_frames,
)

_LOGGER = logging.getLogger(__name__)

DIRECTORY_PORT = 33471
SERVER_PORT = 33475
CLOUD_DIRECTORY = "3.71.207.167"

ASK_DIRECTORY, LOGIN = 0x00, 0x01
PING_SECONDS = b"\x5a"
ROBOT_SILENCE = 240  # the mower pings every 90 seconds


async def find_mower(ignore: set[bytes]) -> bytes:
    """Wait until a mower asks the directory for its server, and return its ID."""
    found: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    async def listen(reader, writer) -> None:
        buffer = bytearray()
        try:
            async with asyncio.timeout(TIMEOUT):
                while chunk := await reader.read(1024):
                    buffer += chunk
                    for frame in split_frames(buffer):
                        robot_id = frame.content[:6]
                        if (
                            (frame.kind, frame.code) == (TYPE_LOGIN, ASK_DIRECTORY)
                            and len(robot_id) == 6
                            and robot_id not in ignore
                            and not found.done()
                        ):
                            found.set_result(robot_id)
                            return  # no answer: the mower tries again by itself
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(listen, None, DIRECTORY_PORT)
    try:
        return await found
    finally:
        server.close()


class LocalClient(RobotClient):
    """Same commands as the cloud client, but the mower connects to us."""

    def __init__(self, robot_id: bytes, address: str, relay: bool, **kwargs) -> None:
        super().__init__("", 0, robot_id, b"", **kwargs)
        self._ping = b""  # here it is the mower that pings
        self._address = ipaddress.IPv4Address(address)
        self._relay = relay
        self._servers: list[asyncio.Server] = []
        self._connections: set[asyncio.StreamWriter] = set()
        self._cloud: asyncio.StreamWriter | None = None
        # who asked what, so that the cloud only sees its own answers
        self._asked: dict[int, deque[tuple[bool, float]]] = {}

    async def connect(self) -> None:
        """Open the two ports. The mower arrives later, on its own."""
        try:
            for handler, port in (
                (self._directory, DIRECTORY_PORT), (self._robot, SERVER_PORT),
            ):
                self._servers.append(
                    await asyncio.start_server(self._guard(handler), None, port)
                )
        except OSError:
            await self.close()
            raise

    async def run(self) -> None:
        """Everything happens in the connection handlers."""

    async def close(self) -> None:
        servers, self._servers = self._servers, []
        for server in servers:
            server.close()
        for writer in list(self._connections):
            writer.close()
        self._writer = None

    def _guard(self, handler):
        async def run(reader, writer) -> None:
            self._connections.add(writer)
            try:
                await handler(reader, writer)
            except (OSError, TimeoutError) as err:
                _LOGGER.debug("Connection ended: %s", repr(err))
            finally:
                self._connections.discard(writer)
                writer.close()

        return run

    async def _directory(self, reader, writer) -> None:
        """Tell our mower to come to us."""
        buffer = bytearray()
        async with asyncio.timeout(60):
            while chunk := await reader.read(1024):
                buffer += chunk
                for frame in split_frames(buffer):
                    if (
                        (frame.kind, frame.code) == (TYPE_LOGIN, ASK_DIRECTORY)
                        and frame.content[:6] == self._id
                    ):
                        where = self._address.packed + SERVER_PORT.to_bytes(2, "big")
                        writer.write(build(TYPE_LOGIN_REPLY, ASK_DIRECTORY, where))
                        await writer.drain()

    async def _robot(self, reader, writer) -> None:
        buffer = bytearray()
        tasks: list[asyncio.Task] = []
        try:
            while True:
                async with asyncio.timeout(ROBOT_SILENCE if tasks else TIMEOUT):
                    chunk = await reader.read(4096)
                if not chunk:
                    return
                buffer += chunk
                for frame in split_frames(buffer):
                    if tasks:
                        self._from_robot(frame, writer)
                        continue
                    if (
                        (frame.kind, frame.code) != (TYPE_LOGIN, LOGIN)
                        or frame.content[:6] != self._id
                    ):
                        return  # not our mower
                    writer.write(build(TYPE_LOGIN_REPLY, LOGIN, b"\x01"))
                    if self._writer is not None:
                        self._writer.close()  # an old connection of the same mower
                    self._writer = writer
                    self._asked.clear()
                    await self._send(read_request(self._id, GET_FIRMWARE))
                    tasks.append(asyncio.create_task(self._ask_regularly(writer)))
                    if self._relay:
                        login = build(frame.kind, frame.code, frame.content)
                        tasks.append(asyncio.create_task(self._keep_cloud(login)))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self._writer is writer:
                self._writer = None
            self._notify()

    async def _ask_regularly(self, writer) -> None:
        try:
            await self._keep_asking()
        except (OSError, TimeoutError):
            writer.close()

    def _from_robot(self, frame: Frame, writer) -> None:
        if frame.kind == TYPE_PING:
            writer.write(build(TYPE_PING_REPLY, frame.code, PING_SECONDS))
            self._to_cloud(frame)
            return
        ours = False
        if frame.kind == TYPE_ROBOT:
            _LOGGER.debug("rx %02x %s", frame.code, frame.content[6:].hex())
            ours = self._answers_us(frame.code)
            self._process(frame)
            self._notify()
        if not ours:
            self._to_cloud(frame)

    def _answers_us(self, code: int) -> bool:
        """True if this frame answers a request made by Home Assistant."""
        queue = self._asked.get(code)
        while queue:
            ours, when = queue.popleft()
            if time.monotonic() - when < CONFIRM_LIMIT:
                return ours
        return False

    def _remember(self, code: int, ours: bool) -> None:
        self._asked.setdefault(code, deque(maxlen=20)).append((ours, time.monotonic()))

    async def _send(self, *frames: bytes) -> None:
        for raw in frames:
            self._remember(raw[4], True)
        await super()._send(*frames)

    # --- optional relay, keeps the CloudHawk app working ---

    def _to_cloud(self, frame: Frame) -> None:
        if self._cloud is not None:
            self._cloud.write(build(frame.kind, frame.code, frame.content))

    async def _find_cloud(self) -> tuple[str, int]:
        reader, writer = await asyncio.open_connection(CLOUD_DIRECTORY, DIRECTORY_PORT)
        try:
            writer.write(build(TYPE_LOGIN, ASK_DIRECTORY, self._id))
            buffer = bytearray()
            while chunk := await reader.read(1024):
                buffer += chunk
                for frame in split_frames(buffer):
                    c = frame.content
                    if frame.kind == TYPE_LOGIN_REPLY and len(c) == 6:
                        return str(ipaddress.IPv4Address(c[:4])), int.from_bytes(c[4:])
            raise ConnectionError("no answer from the directory")
        finally:
            writer.close()

    async def _keep_cloud(self, login: bytes) -> None:
        """Introduce ourselves to the cloud as the mower and pass frames along."""
        delay = RETRY_MIN
        while True:
            started = time.monotonic()
            writer = None
            try:
                async with asyncio.timeout(TIMEOUT):
                    host, port = await self._find_cloud()
                    reader, writer = await asyncio.open_connection(host, port)
                    writer.write(login)
                    await writer.drain()
                self._cloud = writer
                buffer = bytearray()
                while True:
                    async with asyncio.timeout(SILENCE_LIMIT + 90):
                        chunk = await reader.read(4096)
                    if not chunk:
                        raise ConnectionError("closed by the cloud")
                    buffer += chunk
                    for frame in split_frames(buffer):
                        if frame.kind == TYPE_ROBOT and frame.content[:6] == self._id:
                            self._remember(frame.code, False)
                            await RobotClient._send(
                                self, build(frame.kind, frame.code, frame.content)
                            )
            except (OSError, TimeoutError) as err:
                _LOGGER.info("Cloud relay down (%s), retrying in %s s", err, delay)
            finally:
                self._cloud = None
                if writer is not None:
                    writer.close()
            if time.monotonic() - started > RETRY_MAX:
                delay = RETRY_MIN
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)
