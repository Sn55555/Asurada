"""Pull framed F1 datagrams over TCP and send them to the local live receiver."""

import argparse
import socket
import struct
import sys
import time
from pathlib import Path


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("Windows closed the relay")
    return data


def pull(host, port, interface, token, udp, udp_port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        if interface:
            # Darwin IP_BOUND_IF keeps this venue-LAN connection on Wi-Fi.
            connection.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_BOUND_IF", 25),
                                  socket.if_nametoindex(interface))
        connection.settimeout(3)
        connection.connect((host, port))
        connection.sendall(token)
        with connection.makefile("rb") as incoming:
            if read_exact(incoming, 4) != b"ASU1":
                raise ValueError("Windows did not accept the relay token")
            print(f"CONNECTED {host}:{port}", flush=True)
            frames = 0
            last_report = time.monotonic()
            while True:
                size, = struct.unpack("!H", read_exact(incoming, 2))
                if size:
                    if not 29 <= size <= 4096:
                        raise ValueError(f"Invalid F1 datagram size: {size}")
                    udp.sendto(read_exact(incoming, size), ("127.0.0.1", udp_port))
                    frames += 1
                now = time.monotonic()
                if (size and frames == 1) or now - last_report >= 5:
                    print(f"FORWARDED packets={frames}", flush=True)
                    last_report = now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=20779)
    parser.add_argument("--udp-port", type=int, default=20778)
    parser.add_argument("--interface", help="macOS interface for the connection to Windows")
    parser.add_argument("--token-file", required=True, type=Path)
    args = parser.parse_args()
    if args.interface and sys.platform != "darwin":
        parser.error("--interface is supported on macOS")
    token = args.token_file.read_text().strip().encode("ascii")
    if len(token) != 32 or any(byte not in b"0123456789abcdef" for byte in token):
        parser.error("token must be 32 lowercase hexadecimal characters")
    print(f"WAITING for Windows relay on {args.host}:{args.port}", flush=True)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        last_error = None
        while True:
            try:
                pull(args.host, args.port, args.interface, token, udp, args.udp_port)
            except (OSError, ValueError, EOFError) as error:
                reason = str(error)
                if reason != last_error:
                    print(f"RETRY {reason}", flush=True)
                    last_error = reason
                time.sleep(1)


if __name__ == "__main__":
    main()
