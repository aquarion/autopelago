#!/usr/bin/env python3
"""Warn when a service stops preferring post-quantum key exchange.

Reads a JSON config (see roles/atoll_pqc_check). Each check stops after the
server's first handshake reply, so it never logs in. A service passes when it
picks a post-quantum method for clients that offer one AND still accepts older,
classical-only clients. Exits 1 if any service fails.
"""

import json
import os
import smtplib
import socket
import struct
import sys
import time
import urllib.request
from email.message import EmailMessage

TIMEOUT = 15
RETRY_DELAY = 60
# A TLS 1.3 HelloRetryRequest is a ServerHello carrying this fixed "random" (RFC 8446 4.1.3).
HELLO_RETRY = bytes.fromhex("cf21ad74e59a6111be1d8c021e65b891c2a211167abb8c5e079e09e2c8a8339c")
X25519MLKEM768 = 0x11EC
GROUPS = {X25519MLKEM768: "X25519MLKEM768", 0x1D: "X25519", 0x17: "P-256", 0x18: "P-384"}
# Classical group listed first on purpose: the server has to choose post-quantum itself.
OFFERED_GROUPS = (0x1D, X25519MLKEM768, 0x17)
TLS13_CIPHERS = bytes.fromhex("130113021303")
TLS12_CIPHERS = bytes.fromhex("c02bc02fc02cc030cca9cca8009e009fc009c013c00ac014009c009d002f0035")
SIGNATURE_ALGORITHMS = bytes.fromhex("0403050306030804080508060401050106010201")


class CheckError(Exception):
    """The service answered, but not in the way the check needs."""


def vector(data, length_bytes=2):
    """Prefix data with its length, as TLS does everywhere."""
    return len(data).to_bytes(length_bytes, "big") + data


def extension(number, data):
    """Encode one TLS extension."""
    return struct.pack(">H", number) + vector(data)


def client_hello(name, modern):
    """Build a TLS 1.3 hello offering post-quantum, or a classical TLS 1.2 one."""
    groups = OFFERED_GROUPS if modern else (0x1D, 0x17, 0x18)
    extensions = extension(0, vector(b"\0" + vector(name.encode())))
    extensions += extension(10, vector(b"".join(struct.pack(">H", group) for group in groups)))
    extensions += extension(13, vector(SIGNATURE_ALGORITHMS))
    if modern:
        # No key shares, so the server has to name the group it wants in a HelloRetryRequest.
        extensions += extension(43, vector(b"\x03\x04", 1)) + extension(51, vector(b""))
    else:
        extensions += extension(11, b"\x01\x00")
    ciphers = TLS13_CIPHERS if modern else TLS12_CIPHERS
    body = b"\x03\x03" + os.urandom(32) + vector(os.urandom(32), 1)
    body += vector(ciphers) + b"\x01\x00" + vector(extensions)
    return b"\x16\x03\x01" + vector(b"\x01" + vector(body, 3))


def receive(sock, count):
    """Read exactly count bytes."""
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise CheckError("connection closed by the server")
        data += chunk
    return data


def receive_line(sock):
    """Read one line of a text protocol."""
    data = b""
    while not data.endswith(b"\n"):
        data += receive(sock, 1)
    return data.decode("latin1").strip()


def server_hello(sock, name, modern):
    """Send a hello and return the body of the server's ServerHello."""
    sock.sendall(client_hello(name, modern))
    kind, _, length = struct.unpack(">BHH", receive(sock, 5))
    data = receive(sock, length)
    if kind != 22 or data[0] != 2:
        raise CheckError(f"handshake refused (alert {data[1]})" if kind == 21 else "not TLS")
    return data[4:]


def chosen_group(hello):
    """Return the key exchange group named in a HelloRetryRequest."""
    if hello[2:34] != HELLO_RETRY:
        raise CheckError("does not support TLS 1.3")
    position = 34 + 1 + hello[34] + 3 + 2
    while position < len(hello):
        number, length = struct.unpack(">HH", hello[position : position + 4])
        if number == 51:
            return int.from_bytes(hello[position + 4 : position + 6], "big")
        position += 4 + length
    raise CheckError("named no key exchange group")


def connect(target):
    """Open a connection, upgrading IMAP to the point where TLS can start."""
    sock = socket.create_connection((target["host"], target["port"]), TIMEOUT)
    try:
        if target["type"] == "imap":
            receive_line(sock)
            sock.sendall(b"a STARTTLS\r\n")
            reply = receive_line(sock)
            if not reply.startswith("a OK"):
                raise CheckError(f"STARTTLS refused: {reply[:80]}")
    except BaseException:
        sock.close()
        raise
    return sock


def check_tls(target):
    """Return the problems found with a TLS service."""
    problems = []
    with connect(target) as sock:
        group = chosen_group(server_hello(sock, target["host"], True))
    if group != X25519MLKEM768:
        problems.append(f"chose classical {GROUPS.get(group, hex(group))} over post-quantum")
    try:
        with connect(target) as sock:
            server_hello(sock, target["host"], False)
    except CheckError as error:
        problems.append(f"no longer accepts classical TLS 1.2, so old devices break: {error}")
    return problems


def check_ssh(target):
    """Return the problems found with an SSH service."""
    with connect(target) as sock:
        while not receive_line(sock).startswith("SSH-"):
            pass
        sock.sendall(b"SSH-2.0-pqc_check\r\n")
        length = struct.unpack(">I", receive(sock, 4))[0]
        packet = receive(sock, length)
    # Padding length (1), message type (1), cookie (16), then the key exchange name-list.
    size = int.from_bytes(packet[18:22], "big")
    methods = packet[22 : 22 + size].decode().split(",")
    quantum_safe = [name for name in methods if name.startswith(("mlkem", "sntrup"))]
    if not quantum_safe:
        return ["offers no post-quantum key exchange"]
    problems = []
    if methods[0] not in quantum_safe:
        problems.append(f"prefers classical {methods[0]} over post-quantum")
    if not any(name.startswith(("curve25519", "ecdh")) for name in methods):
        problems.append("no longer offers classical key exchange, so old clients break")
    return problems


def check(target):
    """Check one target, trying again once if it doesn't answer."""
    run = check_ssh if target["type"] == "ssh" else check_tls
    for attempt in range(2):
        try:
            return run(target)
        except (OSError, CheckError, struct.error, IndexError) as error:
            failure = f"could not be checked: {error or type(error).__name__}"
        if attempt == 0:
            time.sleep(RETRY_DELAY)
    return [failure]


def label(target):
    """Name a target the way it appears in warnings and metrics."""
    return f"{target['type']} {target['host']}:{target['port']}"


def send_metrics(endpoint, results):
    """Send one pass (1) or fail (0) gauge point per target over OTLP/HTTP."""
    now = str(time.time_ns())
    points = [
        {
            "timeUnixNano": now,
            "asInt": "0" if problems else "1",
            "attributes": [{"key": "target", "value": {"stringValue": name}}],
        }
        for name, problems in results.items()
    ]
    service = {"key": "service.name", "value": {"stringValue": "pqc-check"}}
    metric = {"name": "pqc_check.pass", "unit": "1", "gauge": {"dataPoints": points}}
    scope = {"scope": {"name": "pqc_check"}, "metrics": [metric]}
    resource = {"resource": {"attributes": [service]}, "scopeMetrics": [scope]}
    payload = {"resourceMetrics": [resource]}
    request = urllib.request.Request(
        endpoint.rstrip("/") + "/v1/metrics",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT):
        pass


def send_email(address, subject, body):
    """Hand a message to the mail server on this host."""
    message = EmailMessage()
    message["From"] = message["To"] = address
    message["Subject"] = subject
    message.set_content(body)
    with smtplib.SMTP("127.0.0.1", 25, timeout=TIMEOUT) as server:
        server.send_message(message)


def main():
    """Run every check, then report by log, metrics and (on failure) email."""
    with open(sys.argv[1], encoding="utf-8") as handle:
        config = json.load(handle)
    if "--test-email" in sys.argv:
        send_email(config["email"], "Test from the post-quantum check", "Warnings will reach you.")
        return 0

    results = {label(target): check(target) for target in config["targets"]}
    for name, problems in results.items():
        print(f"{'FAIL' if problems else 'PASS'} {name} {'; '.join(problems)}".rstrip())
    failed = [f"{name}: {'; '.join(problems)}" for name, problems in results.items() if problems]

    status = 1 if failed else 0
    try:
        send_metrics(config["otlp_endpoint"], results)
    except OSError as error:
        print(f"Could not send metrics: {error}", file=sys.stderr)
        status = 1
    if failed:
        subject = f"Post-quantum check: {len(failed)} of {len(results)} services need attention"
        send_email(config["email"], subject, "\n".join(failed) + "\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
