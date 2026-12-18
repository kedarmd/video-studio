"""Minimal stdlib-only OBS WebSocket v5 client."""
import base64
import hashlib
import json
import os
import socket
import struct


class ObsWebSocket:
    def __init__(self, host="127.0.0.1", port=4455, password=""):
        self.sock = socket.create_connection((host, port), timeout=10)
        self._handshake(host, port)
        hello = self._recv_json()
        assert hello["op"] == 0, f"Expected Hello op=0, got {hello}"
        auth_data = hello["d"].get("authentication")
        identify = {"op": 1, "d": {"rpcVersion": 1}}
        if auth_data and password:
            secret = base64.b64encode(
                hashlib.sha256((password + auth_data["salt"]).encode("utf-8")).digest()
            ).decode("ascii")
            auth = base64.b64encode(
                hashlib.sha256((secret + auth_data["challenge"]).encode("utf-8")).digest()
            ).decode("ascii")
            identify["d"]["authentication"] = auth
        self._send_json(identify)
        identified = self._recv_json()
        assert identified["op"] == 2, f"OBS WebSocket auth failed: {identified}"
        self._req_id = 0

    def _handshake(self, host, port):
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)

    def _recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("WebSocket closed")
            buf.extend(chunk)
        return bytes(buf)

    def _recv_frame(self):
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = bytearray(self._recv_exact(length))
            if masked:
                for i in range(length):
                    payload[i] ^= mask[i % 4]
            if opcode == 0x9:
                self._send_frame(0xA, bytes(payload))
                continue
            if opcode == 0x8:
                raise EOFError("WebSocket close frame")
            return bytes(payload)

    def _send_frame(self, opcode, payload: bytes):
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytearray(payload)
        for i in range(length):
            masked[i] ^= mask[i % 4]
        self.sock.sendall(bytes(header) + bytes(masked))

    def _send_json(self, obj):
        self._send_frame(0x1, json.dumps(obj).encode("utf-8"))

    def _recv_json(self):
        return json.loads(self._recv_frame().decode("utf-8"))

    def call(self, request_type, request_data=None):
        self._req_id += 1
        rid = str(self._req_id)
        payload = {"op": 6, "d": {"requestType": request_type, "requestId": rid}}
        if request_data:
            payload["d"]["requestData"] = request_data
        self._send_json(payload)
        while True:
            msg = self._recv_json()
            if msg.get("op") == 7 and msg["d"].get("requestId") == rid:
                status = msg["d"]["requestStatus"]
                if not status.get("result"):
                    raise RuntimeError(f"OBS {request_type} failed: {status}")
                return msg["d"].get("responseData", {})

    def close(self):
        self.sock.close()
