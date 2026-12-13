"""A stand-in D-Bus service and client for the sandbox tests.

    python fake_dbus.py unix:path=<socket> serve NAME [NAME...]
    python fake_dbus.py unix:path=<socket> ping NAME

It speaks just enough of the D-Bus wire protocol to sign in (SASL EXTERNAL) the way
godbus, the Go library, does. `serve` owns the names and answers every method call with
an empty reply: it prints "ready" once it owns them all, then serves until it's killed.
`ping` calls org.freedesktop.DBus.Peer.Ping on NAME and exits 0 on a reply, or 1 with
the error's name. Only the standard library, like the rest of Chargehand.
"""

import os
import socket
import struct
import sys

METHOD_CALL, METHOD_RETURN, ERROR = 1, 2, 3
NO_REPLY_EXPECTED = 0x1
PATH, INTERFACE, MEMBER, ERROR_NAME, REPLY_SERIAL, DESTINATION, SENDER, SIGNATURE = range(1, 9)
DO_NOT_QUEUE = 0x4


class Writer:
    """Little-endian D-Bus marshalling for the few types the header and calls use."""

    def __init__(self) -> None:
        self.data = bytearray()

    def align(self, size: int) -> None:
        self.data += bytes(-len(self.data) % size)

    def byte(self, value: int) -> None:
        self.data.append(value)

    def uint32(self, value: int) -> None:
        self.align(4)
        self.data += struct.pack("<I", value)

    def string(self, text: str) -> None:
        raw = text.encode()
        self.uint32(len(raw))
        self.data += raw + b"\0"

    def signature(self, text: str) -> None:
        raw = text.encode()
        self.byte(len(raw))
        self.data += raw + b"\0"


def message(
    kind: int, serial: int, fields: list[tuple[int, str, object]], body: bytes = b""
) -> bytes:
    out = Writer()
    out.data += b"l"
    out.byte(kind)
    out.byte(0)  # flags
    out.byte(1)  # protocol version
    out.uint32(len(body))
    out.uint32(serial)
    out.uint32(0)  # the header fields' length, filled in below
    for code, sig, value in fields:
        out.align(8)
        out.byte(code)
        out.signature(sig)
        if sig in ("s", "o"):
            out.string(str(value))
        elif sig == "g":
            out.signature(str(value))
        else:
            out.uint32(int(value))
    struct.pack_into("<I", out.data, 12, len(out.data) - 16)
    out.align(8)
    return bytes(out.data) + body


def call(serial: int, member: str, body: bytes = b"", sig: str = "") -> bytes:
    fields = [
        (PATH, "o", "/org/freedesktop/DBus"),
        (INTERFACE, "s", "org.freedesktop.DBus"),
        (MEMBER, "s", member),
        (DESTINATION, "s", "org.freedesktop.DBus"),
    ]
    if sig:
        fields.append((SIGNATURE, "g", sig))
    return message(METHOD_CALL, serial, fields, body)


def receive(conn: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise EOFError("the bus closed the connection")
        data += chunk
    return data


def read_message(conn: socket.socket) -> tuple[int, int, int, dict[int, object]]:
    """The next message's kind, flags, serial and header fields. The body is skipped."""
    head = receive(conn, 16)
    order = "<" if head[:1] == b"l" else ">"
    kind, flags = head[1], head[2]
    body_length, serial, fields_length = struct.unpack_from(f"{order}III", head, 4)
    rest = receive(conn, fields_length + (-(16 + fields_length) % 8) + body_length)
    data, pos, fields = head + rest, 16, {}

    def align(size: int) -> None:
        nonlocal pos
        pos += -pos % size

    while pos < 16 + fields_length:
        align(8)
        code, sig_length = data[pos], data[pos + 1]
        sig = data[pos + 2 : pos + 2 + sig_length].decode()
        pos += 3 + sig_length  # the code, the signature's length, itself and its NUL
        if sig in ("s", "o"):
            align(4)
            (length,) = struct.unpack_from(f"{order}I", data, pos)
            fields[code] = data[pos + 4 : pos + 4 + length].decode()
            pos += 4 + length + 1
        elif sig == "g":
            length = data[pos]
            fields[code] = data[pos + 1 : pos + 1 + length].decode()
            pos += length + 2
        else:
            align(4)
            (fields[code],) = struct.unpack_from(f"{order}I", data, pos)
            pos += 4
    return kind, flags, serial, fields


def connect(address: str) -> socket.socket:
    """A connection that has signed in and sent Hello, whose reply has serial 1."""
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.connect(address.removeprefix("unix:path="))
    conn.sendall(b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\n")
    for expected, then in ((b"OK", b"NEGOTIATE_UNIX_FD\r\n"), (b"AGREE_UNIX_FD", b"BEGIN\r\n")):
        line = b""
        while not line.endswith(b"\r\n"):
            line += receive(conn, 1)
        if not line.startswith(expected):
            raise ConnectionError(f"the bus answered {line!r}")
        conn.sendall(then)
    conn.sendall(call(1, "Hello"))
    return conn


def serve(conn: socket.socket, names: list[str]) -> int:
    serial, pending = 1, {1}
    for name in names:
        serial += 1
        body = Writer()
        body.string(name)
        body.uint32(DO_NOT_QUEUE)
        conn.sendall(call(serial, "RequestName", bytes(body.data), "su"))
        pending.add(serial)
    while pending:
        kind, _, _, fields = read_message(conn)
        if kind == ERROR:
            print(f"fake_dbus: {fields.get(ERROR_NAME)}", file=sys.stderr)
            return 1
        if kind == METHOD_RETURN:
            pending.discard(fields.get(REPLY_SERIAL))
    print("ready", flush=True)
    while True:
        kind, flags, call_serial, fields = read_message(conn)
        if kind == METHOD_CALL and not flags & NO_REPLY_EXPECTED:
            serial += 1
            answer = [(REPLY_SERIAL, "u", call_serial), (DESTINATION, "s", fields[SENDER])]
            conn.sendall(message(METHOD_RETURN, serial, answer))


def ping(conn: socket.socket, name: str) -> int:
    fields = [
        (PATH, "o", "/"),
        (INTERFACE, "s", "org.freedesktop.DBus.Peer"),
        (MEMBER, "s", "Ping"),
        (DESTINATION, "s", name),
    ]
    conn.sendall(message(METHOD_CALL, 2, fields))
    while True:
        kind, _, _, fields = read_message(conn)
        if kind in (METHOD_RETURN, ERROR) and fields.get(REPLY_SERIAL) == 2:
            if kind == ERROR:
                print(f"fake_dbus: {fields.get(ERROR_NAME)}", file=sys.stderr)
                return 1
            return 0


def main(address: str, mode: str, names: list[str]) -> int:
    conn = connect(address)
    return serve(conn, names) if mode == "serve" else ping(conn, names[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
