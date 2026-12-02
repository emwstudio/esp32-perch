#!/usr/bin/env python3
import unittest
from unittest import mock

from wifi_serial import WifiSerial


class FakeSocket:
    def __init__(self, payload=b"PBRD"):
        self.payload = payload
        self.sent = bytearray()
        self.closed = False
        self.timeout = None

    def settimeout(self, value):
        self.timeout = value

    def recv(self, length):
        data, self.payload = self.payload[:length], self.payload[length:]
        return data

    def sendall(self, data):
        self.sent.extend(data)

    def close(self):
        self.closed = True


class WifiSerialTests(unittest.TestCase):
    def test_connect_read_write_and_in_waiting(self):
        sock = FakeSocket()
        adapter = WifiSerial("192.168.4.1", 8765, connector=lambda *_args: sock)
        with mock.patch("wifi_serial.select.select", return_value=([sock], [], [])):
            self.assertEqual(adapter.in_waiting, 1)
        self.assertEqual(adapter.read(2), b"PB")
        self.assertEqual(adapter.write(b"R"), 1)
        self.assertEqual(sock.sent, b"R")

    def test_failed_initial_connection_retries_on_next_read(self):
        sock = FakeSocket()
        calls = iter([OSError("not ready"), sock])
        def connect(*_args):
            result = next(calls)
            if isinstance(result, Exception):
                raise result
            return result

        adapter = WifiSerial("192.168.4.1", 8765, connector=connect)
        self.assertEqual(adapter.read(1), b"")
        with mock.patch("wifi_serial.select.select", return_value=([sock], [], [])):
            self.assertEqual(adapter.in_waiting, 1)
        self.assertEqual(adapter.read(1), b"P")

    def test_write_requires_connection(self):
        adapter = WifiSerial("192.168.4.1", 8765,
                             connector=mock.Mock(side_effect=OSError("offline")))
        with self.assertRaisesRegex(RuntimeError, "not connected"):
            adapter.write(b"data")

    def test_disconnect_reconnects(self):
        first = FakeSocket(b"")
        second = FakeSocket(b"P")
        sockets = iter([first, second])
        adapter = WifiSerial("192.168.4.1", 8765, connector=lambda *_args: next(sockets))
        self.assertEqual(adapter.read(1), b"")
        self.assertTrue(first.closed)
        self.assertEqual(adapter.read(1), b"P")


if __name__ == "__main__":
    unittest.main()
