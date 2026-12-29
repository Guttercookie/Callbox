"""Tiny blocking WebSocket client (localhost only, no TLS). Enough for obs-websocket,
so the app needs nothing beyond plain Python."""
import base64
import os
import socket
import struct


class WSClosed(ConnectionError):
    pass


class WebSocket:
    def __init__(self, host, port, subprotocol=None, timeout=5):
        self.s = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [
            "GET / HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        if subprotocol:
            lines.append(f"Sec-WebSocket-Protocol: {subprotocol}")
        self.s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.s.recv(4096)
            if not chunk:
                raise WSClosed("connection closed during handshake")
            resp += chunk
        head, _, self.buf = resp.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise WSClosed("WebSocket upgrade refused: " + head.split(b"\r\n")[0].decode(errors="replace"))

    def _frame(self, opcode, data):
        hdr = bytearray([0x80 | opcode])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send(self, text):
        self._frame(0x1, text.encode())

    def _exact(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise WSClosed("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._exact(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exact(8))[0]
            mask = self._exact(4) if b2 & 0x80 else None
            data = self._exact(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                raise WSClosed("closed by server")
            if op == 0x9:
                self._frame(0xA, data)
                continue
            if op == 0xA:
                continue
            msg += data
            if b1 & 0x80:
                return msg.decode()

    def pending(self, timeout):
        """True if a message is waiting (or arrives within `timeout` seconds)."""
        import select
        if self.buf:
            return True
        r, _, _ = select.select([self.s], [], [], timeout)
        return bool(r)

    def close(self):
        try:
            self._frame(0x8, b"")
        except Exception:
            pass
        try:
            self.s.close()
        except Exception:
            pass
