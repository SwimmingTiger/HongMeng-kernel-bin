#!/usr/bin/env python3
"""Dump the guest kernel log ring from QEMU's monitor socket."""
import os
import socket
import struct
import sys
import time


def raw_text(data):
    """Return the log text exactly as stored in the klog buffer."""
    if len(data) >= 0x18 and data[:8] == b'FBRXOBKE':
        capacity, length = struct.unpack_from('<II', data, 8)
        if 0x18 + length <= len(data) and length <= capacity:
            return data[0x18:0x18 + length]
    # Unexpected header/layout: fall back to the raw buffer rather than
    # dropping or rewriting any bytes.
    return data


def main():
    if len(sys.argv) not in (3, 4):
        raise SystemExit(
            'usage: dump_klog.py <monitor-socket> <raw-buffer-file> [text-file]'
        )
    sock_path = sys.argv[1]
    out = os.path.abspath(sys.argv[2])
    text_out = os.path.abspath(sys.argv[3]) if len(sys.argv) == 4 else None

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    deadline = time.time() + 3
    while True:
        try:
            s.connect(sock_path)
            break
        except (FileNotFoundError, ConnectionRefusedError):
            if time.time() > deadline:
                raise
            time.sleep(0.05)

    # Read the greeting so it doesn't get mixed into later output.
    try:
        s.settimeout(0.2)
        s.recv(4096)
    except socket.timeout:
        pass

    # The kernel log ring used by the elfloader/kernel is at this phys address.
    cmd = 'pmemsave 0xbeb04000 0x80000 "%s"\n' % out
    s.sendall(cmd.encode())

    size = 0x80000
    for _ in range(50):
        if os.path.exists(out) and os.path.getsize(out) >= size:
            break
        time.sleep(0.1)
    s.close()

    if not os.path.exists(out) or os.path.getsize(out) < size:
        raise SystemExit('pmemsave did not produce %s' % out)

    if text_out is not None:
        with open(out, 'rb') as f:
            text = raw_text(f.read(size))
        with open(text_out, 'wb') as f:
            f.write(text)


if __name__ == '__main__':
    main()
