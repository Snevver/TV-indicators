"""A small connection to cTrader's Open API: protobuf over TLS, one request at a time, events in between go to `on_event`."""
import socket
import ssl
import struct
import time

from messages import OpenApiCommonMessages_pb2 as common, OpenApiMessages_pb2 as oa

DEMO = ("demo.ctraderapi.com", 5035)  # there is no way in this bot to reach the live host
TYPES = {}
for _m in (common, oa):
    for _n in dir(_m):
        _c = getattr(_m, _n)
        if _n.startswith("Proto") and hasattr(_c, "DESCRIPTOR") and "payloadType" in getattr(_c.DESCRIPTOR, "fields_by_name", {}) and _n != "ProtoMessage":
            TYPES[_c().payloadType] = _c


class ApiError(Exception):
    """cTrader said no. `code` is its error code."""
    def __init__(self, code, text=""):
        super().__init__(f"{code} {text}".strip())
        self.code = code


class Link:
    def __init__(self, on_event, address=DEMO, tls=True):
        self.on_event, self.buf, self.n, self.sent = on_event, b"", 0, time.monotonic()
        s = socket.create_connection(address, timeout=15)
        self.sock = ssl.create_default_context().wrap_socket(s, server_hostname=address[0]) if tls else s

    def close(self):
        self.sock.close()

    def send(self, msg, mid=""):
        raw = common.ProtoMessage(payloadType=msg.payloadType, payload=msg.SerializeToString(), clientMsgId=mid).SerializeToString()
        self.sock.settimeout(15)
        self.sock.sendall(struct.pack(">I", len(raw)) + raw)
        self.sent = time.monotonic()

    def read(self, wait):
        """The next (id, message), or None when nothing came within `wait` seconds."""
        if time.monotonic() - self.sent > 10:
            self.send(common.ProtoHeartbeatEvent())
        end = time.monotonic() + wait
        while True:
            if len(self.buf) >= 4:
                size = struct.unpack(">I", self.buf[:4])[0]
                if len(self.buf) >= 4 + size:
                    raw, self.buf = self.buf[4:4 + size], self.buf[4 + size:]
                    m = common.ProtoMessage.FromString(raw)
                    kind = TYPES.get(m.payloadType)
                    return m.clientMsgId, (kind.FromString(m.payload) if kind else None)
            left = end - time.monotonic()
            if left <= 0:
                return None
            self.sock.settimeout(left)
            try:
                data = self.sock.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError):
                return None
            if not data:
                raise ConnectionError("cTrader closed the connection")
            self.buf += data

    def pump(self, wait):
        """Handle events for at most `wait` seconds, returning after the first one."""
        got = self.read(wait)
        if got and got[1] is not None:
            self._event(got[1])

    def _event(self, m):
        if isinstance(m, (oa.ProtoOAClientDisconnectEvent, oa.ProtoOAAccountDisconnectEvent, oa.ProtoOAAccountsTokenInvalidatedEvent)):
            raise ConnectionError(f"{type(m).__name__} {getattr(m, 'reason', '')}")
        self.on_event(m)

    def ask(self, msg, wait=15):
        self.n += 1
        mid, end = f"q{self.n}", time.monotonic() + wait
        self.send(msg, mid)
        while time.monotonic() < end:
            got = self.read(end - time.monotonic())
            if not got or got[1] is None:
                continue
            who, m = got
            if who != mid:
                self._event(m)
                continue
            if isinstance(m, (oa.ProtoOAErrorRes, common.ProtoErrorRes, oa.ProtoOAOrderErrorEvent)):
                raise ApiError(m.errorCode, m.description)
            if isinstance(m, oa.ProtoOAExecutionEvent):
                self.on_event(m)
                if m.errorCode:
                    raise ApiError(m.errorCode)
            return m
        raise ConnectionError(f"no answer to {type(msg).__name__}")
