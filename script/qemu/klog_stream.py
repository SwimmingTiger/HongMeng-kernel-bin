#!/usr/bin/env python3
"""Stream the K7 klog text while the guest is booting.

The kernel log is not a file written by QEMU; it is a text buffer in guest
RAM with an FBRXOBKE header (capacity at +8, used length at +12, text at
+0x18).  This script polls the buffer through the QEMU monitor and prints new
text as soon as the used length grows.
"""
import os
import socket
import struct
import sys
import time

KLOG_ADDR = 0xBEB04000
KLOG_SIZE = 0x80000
HEADER_SIZE = 0x18
MAGIC = b'FBRXOBKE'


class Monitor:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(2)
        deadline = time.time() + 3
        while True:
            try:
                self.s.connect(path)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if time.time() > deadline:
                    raise
                time.sleep(0.05)
        try:
            self.s.settimeout(0.2)
            self.s.recv(4096)
        except socket.timeout:
            pass

    def drain(self):
        self.s.settimeout(0.01)
        while True:
            try:
                data = self.s.recv(4096)
                if not data:
                    break
            except socket.timeout:
                break

    def pmemsave(self, addr, size, path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.s.sendall(('pmemsave 0x%x 0x%x "%s"\n' % (addr, size, path)).encode())
        deadline = time.time() + 2
        data = None
        while time.time() < deadline:
            try:
                if os.path.getsize(path) >= size:
                    with open(path, 'rb') as f:
                        data = f.read(size)
                    break
            except FileNotFoundError:
                pass
            time.sleep(0.002)
        self.drain()
        if data is None:
            raise TimeoutError('pmemsave timed out')
        return data

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def main():
    if len(sys.argv) < 3:
        raise SystemExit('usage: klog_stream.py <monitor-socket> <text-file> [interval]')
    sock_path = sys.argv[1]
    text_path = os.path.abspath(sys.argv[2])
    interval = float(sys.argv[3]) if len(sys.argv) > 3 else 0.02
    here = os.path.dirname(os.path.abspath(__file__))
    head_path = os.path.join(here, 'klog_head.bin')
    chunk_path = os.path.join(here, 'klog_chunk.bin')

    try:
        mon = Monitor(sock_path)
    except OSError:
        return

    prev_len = 0
    text = bytearray()
    try:
        while True:
            try:
                header = mon.pmemsave(KLOG_ADDR, 0x20, head_path)
            except (OSError, TimeoutError):
                break
            if header[:8] != MAGIC:
                time.sleep(interval)
                continue
            capacity, length = struct.unpack_from('<II', header, 8)
            if length > capacity or length > KLOG_SIZE - HEADER_SIZE:
                time.sleep(interval)
                continue
            if length < prev_len:
                prev_len = 0
                text.clear()
            if length > prev_len:
                new_size = length - prev_len
                addr = KLOG_ADDR + HEADER_SIZE + prev_len
                try:
                    chunk = mon.pmemsave(addr, new_size, chunk_path)
                except (OSError, TimeoutError):
                    break
                text.extend(chunk)
                prev_len = length
                # Print exactly the new raw log text.
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                tmp = text_path + '.tmp'
                with open(tmp, 'wb') as f:
                    f.write(text)
                os.replace(tmp, text_path)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        mon.close()


if __name__ == '__main__':
    main()
