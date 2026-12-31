# WebSocket listeners for web clients (RFC 6455): the handshake, the two IRCv3
# subprotocols, origins, frames, proxies that are trusted to say where the client
# is, and reloading the module. test/conf/websocket.sh gives a.test a plain port
# and a TLS one, and b.test a plain one.
from lib.harness import *
from lib.common import *

import base64

A_WS = int(os.environ.get('JUNO_TEST_A_WS') or 0)

A_WSS = int(os.environ.get('JUNO_TEST_A_WSS') or 0)

B_WS = int(os.environ.get('JUNO_TEST_B_WS') or 0)

WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 1, 2, 8, 9, 10

# a WebSocket client (RFC 6455), with just what the tests need. each IRC line
# is one message.
class WS:
    def __init__(s, port=None, protocols=('binary.ircv3.net', 'text.ircv3.net'),
                 origin=None, tls=False, version='13', headers=()):
        sock = socket.create_connection(('127.0.0.1', port or A_WS))
        if tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(sock)
        sock.settimeout(0.2)
        s.sock, s.buf, s.log, s.ops, s.payloads = sock, b'', [], set(), []
        s.closes, s.closed, s.nick = [], False, None
        key = base64.b64encode(os.urandom(16)).decode()
        head = ['GET / HTTP/1.1', 'Host: 127.0.0.1', 'Upgrade: websocket',
                'Connection: Upgrade', f'Sec-WebSocket-Key: {key}',
                f'Sec-WebSocket-Version: {version}']
        if protocols:
            head.append('Sec-WebSocket-Protocol: ' + ', '.join(protocols))
        if origin:
            head.append(f'Origin: {origin}')
        head += headers
        sock.sendall(('\r\n'.join(head) + '\r\n\r\n').encode())
        end = time.time() + 5
        while b'\r\n\r\n' not in s.buf and not s.closed and time.time() < end:
            s._recv()
        resp, _, s.buf = s.buf.partition(b'\r\n\r\n')
        lines = resp.decode('utf-8', 'replace').split('\r\n')
        s.status = lines[0]
        s.headers = {k.strip().lower(): v.strip() for k, _, v in
                     (l.partition(':') for l in lines[1:])}
        want = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        s.accepted = s.status.startswith('HTTP/1.1 101 ') and \
            s.headers.get('sec-websocket-accept') == want
        s.protocol = s.headers.get('sec-websocket-protocol')

    def _recv(s):
        try:
            d = s.sock.recv(65536)
            if not d:
                s.closed = True
            s.buf += d
        except socket.timeout:
            pass
        except (OSError, ssl.SSLError):
            s.closed = True

    # a frame from the client, which is masked
    @staticmethod
    def frame(op, payload, fin=True, mask=True):
        if isinstance(payload, str):
            payload = payload.encode('utf-8', 'surrogateescape')
        n, m = len(payload), 0x80 if mask else 0
        head = bytes([(0x80 if fin else 0) | op])
        if n < 126:
            head += bytes([m | n])
        elif n < 65536:
            head += bytes([m | 126]) + n.to_bytes(2, 'big')
        else:
            head += bytes([m | 127]) + n.to_bytes(8, 'big')
        if mask:
            key = os.urandom(4)
            head += key
            payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
        return head + payload

    def send_frame(s, op, payload, **kw):
        try:
            s.sock.sendall(s.frame(op, payload, **kw))
        except OSError:
            s.closed = True

    def send(s, line):
        s.send_frame(OP_BINARY if s.protocol == 'binary.ircv3.net'
                     else OP_TEXT, line)

    # frames from the server, which aren't masked
    def _frames(s):
        while len(s.buf) >= 2:
            op, n, off = s.buf[0] & 0x0F, s.buf[1] & 0x7F, 2
            if n == 126:
                n, off = int.from_bytes(s.buf[2:4], 'big'), 4
            elif n == 127:
                n, off = int.from_bytes(s.buf[2:10], 'big'), 10
            if len(s.buf) < off + n:
                return
            payload, s.buf = s.buf[off:off + n], s.buf[off + n:]
            yield op, payload

    # IRC lines received. pings are answered; other frames are recorded.
    def read(s, t=0.6):
        out, end = [], time.time() + t
        while time.time() < end and not s.closed:
            s._recv()
            for op, payload in s._frames():
                if op == OP_CLOSE:
                    s.closes.append(payload)
                    continue
                if op in (OP_PING, OP_PONG):
                    s.payloads.append((op, payload))
                    continue
                s.ops.add(op)
                s.payloads.append((op, payload))
                l = payload.decode('utf-8', 'surrogateescape')
                if l.startswith('PING'):
                    s.send('PONG' + l[4:])
                    continue
                out.append(l)
                s.log.append(l)
        return out

    def wait(s, what, t=5):
        end = time.time() + t
        while time.time() < end and not s.closed:
            for l in s.read(0.3):
                if what in l:
                    return l
        raise Exception(f'websocket: timeout waiting for {what}; '
                        f'log tail: {s.log[-10:]}')

    def register(s, base='ws'):
        s.nick = nick(base)
        s.send(f'NICK {s.nick}')
        s.send(f'USER u 0 * :Web Client')
        s.wait(' 001 ')
        s.read(0.5)
        return s

def ws_port():
    if not A_WS:
        raise Skip('no WebSocket port')

@test
def websocket_binary_registers_and_chats():
    ws_port()
    w = WS()
    assert w.accepted, f'handshake failed: {w.status} {w.headers}'
    assert w.protocol == 'binary.ircv3.net', f'subprotocol: {w.protocol}'
    w.register()
    c = client('wc', A, caps=[])
    w.send(f'PRIVMSG {c.nick} :hello from the web')
    assert find(drain(c)[0], lambda l: l.endswith(':hello from the web')), \
        'message from the WebSocket client not delivered'
    c.send(f'PRIVMSG {w.nick} :hello back')
    assert w.wait('hello back').endswith(' :hello back')
    assert w.ops == {OP_BINARY}, f'not binary messages: {w.ops}'
    bad = [p for op, p in w.payloads if b'\r' in p or b'\n' in p]
    assert not bad, f'messages with CR or LF: {bad[:3]}'

@test
def websocket_text_respects_client_preference():
    ws_port()
    w = WS(protocols=('text.ircv3.net', 'binary.ircv3.net'))
    assert w.accepted and w.protocol == 'text.ircv3.net', \
        f'{w.status} subprotocol: {w.protocol}'
    w.register()
    assert w.ops == {OP_TEXT}, f'not text messages: {w.ops}'

@test
def websocket_without_subprotocol_uses_text():
    ws_port()
    for protocols in ((), ('irc', 'something.else')):
        w = WS(protocols=protocols)
        assert w.accepted, f'{protocols}: {w.status}'
        assert w.protocol is None, f'{protocols}: subprotocol {w.protocol}'
        w.register()
        assert w.ops == {OP_TEXT}, f'{protocols}: not text messages: {w.ops}'

@test
def websocket_origins_checked():
    ws_port()
    for origin in ('https://web.example', 'https://chat.allowed.example', None):
        w = WS(origin=origin)
        assert w.accepted, f'{origin} refused: {w.status}'
    for origin in ('https://evil.example', 'https://web.example.evil.example',
                   'http://web.example'):
        w = WS(origin=origin)
        assert w.status.startswith('HTTP/1.1 403 '), f'{origin}: {w.status}'
        w.read(1)
        assert w.closed, f'{origin}: connection left open'

@test
def websocket_bad_handshakes_refused():
    ws_port()
    w = WS(version='8')
    assert w.status.startswith('HTTP/1.1 426 ') and \
        w.headers.get('sec-websocket-version') == '13', \
        f'old version: {w.status} {w.headers}'
    s = raw(A_WS)
    s.sendall(b'GET / HTTP/1.1\r\nHost: x\r\n\r\n')
    l = raw_read(s)
    assert l[0].startswith('HTTP/1.1 400 ') and '<closed>' in l, \
        f'plain HTTP request: {l}'

@test
def websocket_fragments_and_control_frames():
    ws_port()
    w = WS().register()
    c = client('wf', A, caps=[])
    w.send_frame(OP_TEXT, f'PRIVMSG {c.nick} :one ', fin=False)
    w.send_frame(OP_PING, b'are you there')
    w.send_frame(0, 'two ', fin=False)
    w.send_frame(0, 'three\r\n')
    assert find(drain(c)[0], lambda l: l.endswith(':one two three')), \
        'fragmented message not delivered'
    w.read(0.5)
    assert (OP_PONG, b'are you there') in w.payloads, \
        f'no pong: {w.payloads[-3:]}'

@test
def websocket_line_two_bytes_shorter():
    ws_port()
    for extra, ok in ((0, True), (1, False)):
        w = WS().register()
        line = 'PING :'
        w.send(line + 'x' * (2046 + extra - len(line)))
        la = w.read(1.5)
        error = find(la, lambda l: cmd_of(l) == 'ERROR')
        assert bool(error) != ok, f'{2046 + extra} bytes: {la[-2:]}'
        if not ok:
            assert 'Exceeded 2046 bytes' in error[0], error

@test
def websocket_protocol_errors_close():
    ws_port()
    for name, frame, code in (
            ('unmasked', WS.frame(OP_TEXT, 'PING :x', mask=False), 1002),
            ('bad UTF-8', WS.frame(OP_TEXT, b'PING :\xff'), 1007),
            ('continuation', WS.frame(0, 'PING :x'), 1002)):
        w = WS().register()
        w.sock.sendall(frame)
        w.read(1.5)
        assert w.closes and w.closes[0][:2] == code.to_bytes(2, 'big'), \
            f'{name}: close frames {w.closes}'
        assert w.closed, f'{name}: connection left open'

@test
def websocket_close_handshake():
    ws_port()
    w = WS().register()
    w.send_frame(OP_CLOSE, (1000).to_bytes(2, 'big') + b'bye')
    w.read(1.5)
    assert len(w.closes) == 1, f'close frames: {w.closes}'
    assert w.closed, 'connection left open'

@test
def websocket_over_tls_is_secure():
    if not A_WSS:
        raise Skip('no WebSocket TLS port (needs IO::Async::SSL and openssl)')
    w = WS(port=A_WSS, tls=True)
    assert w.accepted, f'handshake failed: {w.status}'
    w.register()
    w.send(f'WHOIS {w.nick}')
    w.wait(' 318 ')
    assert find(w.log, lambda l: ' 671 ' in l), \
        f'not a secure connection: {w.log[-8:]}'

# a WebSocket client's own WHOIS: its 378 (address) line, and whether it's
# secure (671)
def ws_whois_self(w):
    mark = len(w.log)
    w.send(f'WHOIS {w.nick}')
    w.wait(' 318 ')
    lines = w.log[mark:]
    host = find(lines, lambda l: ' 378 ' in l)
    assert host, f'no 378: {lines}'
    return host[0], bool(find(lines, lambda l: ' 671 ' in l))

# a.test trusts 127.0.0.0/8 as a proxy which sends X-Forwarded-For, with
# secure on. the client's address is the last one in the header which isn't a
# trusted proxy; if there's none, it's the proxy's own.
@test
def websocket_trusted_proxy_gives_address():
    ws_port()
    for xff, want in (('198.51.100.7', '198.51.100.7'),
                      ('203.0.113.1, 198.51.100.8, 127.0.0.1', '198.51.100.8'),
                      ('[2001:DB8::5]:4711', '2001:db8::5'),
                      ('198.51.100.9:4711', '198.51.100.9'),
                      ('198.51.100.10, unknown', '127.0.0.1'),
                      (None, '127.0.0.1')):
        headers = [f'X-Forwarded-For: {xff}'] if xff is not None else []
        w = WS(headers=headers)
        assert w.accepted, f'{xff}: {w.status}'
        w.register()
        host, secure = ws_whois_self(w)
        assert host.endswith(f' {want}'), f'{xff}: {host}'
        assert not secure, f'{xff}: secure without X-Forwarded-Proto'

@test
def websocket_trusted_proxy_says_secure():
    ws_port()
    for proto, want in (('https', True), ('http, https', True),
                        ('https, http', False)):
        w = WS(headers=['X-Forwarded-For: 198.51.100.11',
                        f'X-Forwarded-Proto: {proto}']).register()
        host, secure = ws_whois_self(w)
        assert host.endswith(' 198.51.100.11'), f'{proto}: {host}'
        assert secure == want, f'{proto}: secure is {secure}'

# b.test trusts no proxy, so the headers are ignored
@test
def websocket_untrusted_proxy_headers_ignored():
    if not B_WS:
        raise Skip('no WebSocket port on b.test')
    w = WS(port=B_WS, headers=['X-Forwarded-For: 198.51.100.12',
                               'CF-Connecting-IP: 198.51.100.12',
                               'X-Forwarded-Proto: https']).register()
    host, secure = ws_whois_self(w)
    assert host.endswith(' 127.0.0.1'), f'address from a header: {host}'
    assert not secure, 'secure from a header'

# WebSocket is a module. reloading it keeps its clients; unloading it closes
# them and its port refuses new ones until it's loaded again.
@test
def websocket_module_reload_and_unload():
    if not B_WS:
        raise Skip('no WebSocket port on b.test')
    o = oper('wm', B)
    w = WS(port=B_WS).register()
    try:
        o.send('MODRELOAD WebSocket')
        o.read(1)
        w.send('PING :still-here')
        assert w.wait('still-here'), 'no reply after MODRELOAD'

        o.send('MODUNLOAD WebSocket')
        o.read(1)
        w.read(1)
        assert w.closed and w.closes, f'not closed on unload: {w.log[-3:]}'
        assert find(w.log, lambda l: l.startswith('ERROR ')), \
            f'no ERROR before the close: {w.log[-3:]}'
        try:
            r = WS(port=B_WS)
            assert not r.accepted, f'handshake answered while unloaded: {r.status}'
        except OSError:
            pass                    # closed before the request was sent
    finally:
        o.send('MODLOAD WebSocket')
        o.read(1)
    w = WS(port=B_WS)
    assert w.accepted, f'handshake failed after MODLOAD: {w.status}'
    w.register()
