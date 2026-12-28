"""Console commands over RCON."""
import socket
import struct

from .errors import Problem

AUTH, AUTH_REPLY, COMMAND = 3, 2, 2
TIMEOUT = 10
# A long reply comes in several packets, and nothing marks the last one.
MORE_TIMEOUT = 0.5


def _send(connection, number, kind, body):
    payload = struct.pack("<ii", number, kind) + body.encode("utf-8") + b"\0\0"
    connection.sendall(struct.pack("<i", len(payload)) + payload)


def _exactly(connection, size):
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise ConnectionError("the server closed the connection")
        data += chunk
    return data


def _receive(connection):
    (size,) = struct.unpack("<i", _exactly(connection, 4))
    if not 10 <= size <= 1 << 20:
        raise ConnectionError("this is not an RCON server")
    data = _exactly(connection, size)
    return *struct.unpack("<ii", data[:8]), data[8:-2]


def send_command(host, port, password, command):
    """Returns the server's reply."""
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT) as connection:
            _send(connection, 1, AUTH, password)
            while True:  # an empty packet can come before the answer
                number, kind, _ = _receive(connection)
                if kind == AUTH_REPLY:
                    break
            if number == -1:
                raise Problem("The server refused the RCON password.")
            _send(connection, 2, COMMAND, command)
            reply = [_receive(connection)[2]]
            connection.settimeout(MORE_TIMEOUT)
            try:
                while True:
                    reply.append(_receive(connection)[2])
            except (TimeoutError, ConnectionError):
                pass
    except OSError as error:
        raise Problem(f"No RCON connection to {host}:{port}: {error}") from None
    return b"".join(reply).decode("utf-8", errors="replace").rstrip()
