"""mitmproxy addon: prints the mower ID and the access code used by the CloudHawk app.

    mitmweb --mode wireguard --allow-hosts ":33473$" -s find_codes.py

It only listens. It sends nothing to the mower and saves nothing to disk.
"""

import logging

HEAD = b"\x55\xaa"
LOGIN, SESSION = 0x01, 0x02


def frames(buffer: bytearray):
    """Yield complete, valid 55 AA frames and leave a partial one in the buffer."""
    while (start := buffer.find(HEAD)) >= 0:
        del buffer[:start]
        if len(buffer) < 3 or len(buffer) < buffer[2] + 4:
            return
        end = buffer[2] + 4
        raw = bytes(buffer[:end])
        if raw[2] < 2 or sum(raw[:-1]) & 0xFF != raw[-1]:
            del buffer[:2]
            continue
        del buffer[:end]
        yield raw


class FindCodes:
    def __init__(self) -> None:
        self.buffers: dict[str, bytearray] = {}
        self.seen: set[bytes] = set()

    def show(self, label: str, value: bytes) -> None:
        if value not in self.seen:
            self.seen.add(value)
            logging.warning("%s: %s", label, value.hex())

    def tcp_message(self, flow) -> None:
        message = flow.messages[-1]
        if not message.from_client:
            return
        buffer = self.buffers.setdefault(flow.id, bytearray())
        buffer += message.content
        for raw in frames(buffer):
            if raw[3] == LOGIN:
                host, port = flow.server_conn.address[:2]
                logging.warning("Server: %s   Port: %s", host, port)
                self.show("Access code (SECRET)", raw)
            elif raw[3] == SESSION and len(raw) >= 12:
                self.show("Mower ID", raw[5:11])

    def tcp_end(self, flow) -> None:
        self.buffers.pop(flow.id, None)


addons = [FindCodes()]
