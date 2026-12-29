# UTF8ONLY.
from lib.harness import *

@test
def utf8only_valid_passes():
    a = client('ua', A, caps=ALL)
    b = client('ub', A, caps=[])
    a.send(f'PRIVMSG {b.nick} :caf\u00e9 \u2603')
    la, lb = drain(a, b)
    p = find(lb, lambda l: 'PRIVMSG' in l)
    assert p and p[0].endswith('caf\u00e9 \u2603'), f'valid utf8 mangled: {p}'
    assert not find(la, lambda l: 'INVALID_UTF8' in l), f'valid utf8 flagged: {la}'

@test
def utf8only_invalid_rejected():
    a = client('ui', A, caps=ALL)
    b = client('uj', A, caps=[])
    a.send(f'PRIVMSG {b.nick} :bad '.encode() + b'\xff\xfe bytes')
    la, lb = drain(a, b)
    assert find(la, lambda l: 'INVALID_UTF8' in l), f'no FAIL/WARN INVALID_UTF8: {la}'
    assert not find(lb, lambda l: 'PRIVMSG' in l), f'invalid utf8 delivered: {lb}'

@test
def utf8only_server_handshake_not_checked():
    f = Fake(desc=b'caf\xe9 server')
    try:
        assert f.ready, f'link with a non-UTF-8 description refused: {f.log}'
        assert not find(f.log, lambda l: 'INVALID_UTF8' in l), f.log
    finally:
        f.close()

@test
def utf8only_invalid_utf8_from_servers():
    # it never reaches clients, but it is relayed to other servers unchanged,
    # so two channels whose names differ in invalid bytes stay apart
    a = client('uv', A, caps=ALL)
    b = client('uw', B, caps=[])
    n = next(_n)
    f = Fake()
    try:
        uid = f.uid(a.nick)
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9aa {now} + fakeone u fake.host fake.host 127.0.0.9 :Fake One',
               f':9 UID 9ab {now} + faketwo u fake.host fake.host 127.0.0.9 :Fake Two',
               b':9aa JOIN #caf\xe9%d %d' % (n, now),
               b':9ab JOIN #caf\xe8%d %d' % (n, now),
               f':9 ENDBURST {now}',
               b'@+example=\xff\xfe :9aa PRIVMSG %s :bad \xe9 text' % uid.encode())
        la = drain(a)[0]
        p = find(la, lambda l: cmd_of(l) == 'PRIVMSG')
        assert p and valid_utf8(p[0]), f'invalid UTF-8 sent to a client: {p}'
        assert p[0].endswith('bad � text'), p
        assert '+example' not in tags_of(p[0]), f'tag with an invalid value kept: {p}'
        for c in (a, b):
            c.send('LIST')
            chans = find(c.read(1.5), lambda l: ' 322 ' in l and f'#caf�{n} ' in l)
            assert len(chans) == 2 and all(map(valid_utf8, chans)), \
                f'{c.nick}: channels merged or not valid UTF-8: {chans}'
    finally:
        f.close()
