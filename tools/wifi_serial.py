"""Small retrying TCP adapter with the serial methods used by the bridge."""
import select
import socket


class WifiSerial:
    def __init__(self, host, port, connector=None):
        self.host = host
        self.port = port
        self.connector = connector or socket.create_connection
        self._socket = None
        self.dtr = False
        self.rts = False

    def _connect(self):
        if self._socket is not None:
            return True
        try:
            self._socket = self.connector((self.host, self.port), 1)
            self._socket.settimeout(0.02)
            return True
        except OSError:
            self._socket = None
            return False

    def _disconnect(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    @property
    def in_waiting(self):
        if not self._connect():
            return 0
        readable, _, _ = select.select([self._socket], [], [], 0)
        return 1 if readable else 0

    def read(self, length):
        if not self._connect():
            return b""
        try:
            data = self._socket.recv(max(1, length))
            if not data:
                self._disconnect()
            return data
        except socket.timeout:
            return b""
        except OSError:
            self._disconnect()
            return b""

    def write(self, data):
        if not self._connect():
            raise RuntimeError("WiFi bridge not connected")
        try:
            self._socket.sendall(data)
            return len(data)
        except OSError:
            self._disconnect()
            raise RuntimeError("WiFi bridge not connected")

    def reset_input_buffer(self):
        pass
