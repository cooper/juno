# What every test uses: a client connection, fake JELP and TS6 servers, and the
# @test decorator. The tests are in test/cases/, one file per subject; test/run.sh
# sets the servers up and test/run.py runs them. See test/README.md.
#
# environment:
#   JUNO_TEST_A     client port of the first server (a.test)
#   JUNO_TEST_B     client port of the second server (b.test)
#   JUNO_TEST_A_TS6 TS6 port of the first server
#   JUNO_TEST_A_SSL TLS client port of the first server (optional)
#   JUNO_TEST_SSL_DIR  directory with client.pem and client.key (optional)
#   JUNO_TEST_LOG   log file of the first server
import os, re, ssl, sys, time, socket, hashlib, itertools, traceback

# lines are decoded with surrogateescape, so invalid UTF-8 can be detected
sys.stdout.reconfigure(errors='backslashreplace')

A = int(os.environ.get('JUNO_TEST_A', 16667))
B = int(os.environ.get('JUNO_TEST_B', 26667))
A_TS6 = int(os.environ.get('JUNO_TEST_A_TS6', 16668))
A_SSL = int(os.environ.get('JUNO_TEST_A_SSL') or 0)
SSL_DIR = os.environ.get('JUNO_TEST_SSL_DIR', '')
LOG = os.environ.get('JUNO_TEST_LOG', '')

ALL = ['message-tags', 'echo-message', 'account-tag', 'batch', 'server-time',
       'labeled-response', 'setname', 'standard-replies', 'away-notify',
       'chghost', 'invite-notify', 'extended-join', 'multi-prefix',
       'userhost-in-names', 'account-notify']

# a client connection
class C:
    # pre: lines to send before registration completes (before CAP END)
    def __init__(s, nick, port=A, caps=None, user='u', real='Real Name',
                 pre=()):
        s.nick = nick
        s.sock = socket.create_connection(('127.0.0.1', port))
        s.sock.settimeout(0.2)
        s.buf, s.log, s.acked = b'', [], []
        if caps is not None:
            s.send('CAP LS 302')
        s.send(f'NICK {nick}')
        if caps is None:
            for l in pre:
                s.send(l)
        s.send(f'USER {user} 0 * :{real}')
        if caps is not None:
            offered, end = set(), time.time() + 3
            while time.time() < end:
                for l in s.read(0.3):
                    if ' CAP ' in l and ' LS ' in l:
                        offered.update(t.split('=')[0]
                            for t in l.split(' :', 1)[1].split())
                        if ' LS * ' not in l:
                            end = 0
            want = [c for c in caps if c in offered]
            if want:
                s.send('CAP REQ :' + ' '.join(want))
                if ' ACK ' in s.wait(' CAP '):
                    s.acked = want
            for l in pre:
                s.send(l)
            s.send('CAP END')
        s.wait(' 001 ')
        s.read(0.5)

    def send(s, line):
        if isinstance(line, str):
            line = line.encode('utf-8', 'surrogateescape')
        s.sock.sendall(line + b'\r\n')

    def read(s, t=0.6):
        out, end = [], time.time() + t
        while time.time() < end:
            try:
                d = s.sock.recv(65536)
                if not d:
                    break
                s.buf += d
            except socket.timeout:
                pass
            while b'\r\n' in s.buf:
                l, s.buf = s.buf.split(b'\r\n', 1)
                l = l.decode('utf-8', 'surrogateescape')
                if l.startswith('PING'):
                    s.send('PONG' + l[4:])
                    continue
                out.append(l)
                s.log.append(l)
        return out

    def wait(s, what, t=5):
        end = time.time() + t
        while time.time() < end:
            for l in s.read(0.3):
                if what in l:
                    return l
        raise Exception(f'{s.nick}: timeout waiting for {what}; '
                        f'log tail: {s.log[-10:]}')

# true if a server sees another in LINKS
def linked(port, name, n='linkwait'):
    try:
        c = C(n, port)
        c.send('LINKS')
        return any(name in l for l in c.read(1.5))
    except Exception:
        return False

_n = itertools.count()
results = []
only = set()   # test names to run; empty for all (test/run.py sets it)

def nick(base):
    return f'{base}{next(_n)}'

def tags_of(line):
    if not line.startswith('@'):
        return {}
    out = {}
    for t in line[1:].split(' ', 1)[0].split(';'):
        k, _, v = t.partition('=')
        out[k] = v
    return out

def strip_tags(line):
    return line.split(' ', 1)[1] if line.startswith('@') else line

def cmd_of(line):
    parts = strip_tags(line).split(' ')
    return parts[1] if parts[0].startswith(':') else parts[0]

def params_of(line):
    parts = strip_tags(line).split(' ')
    if parts[0].startswith(':'):
        parts = parts[1:]
    out = []
    for i, p in enumerate(parts[1:]):
        if p.startswith(':'):
            out.append(' '.join(parts[1 + i:])[1:])
            break
        out.append(p)
    return out

def find(lines, pred):
    return [l for l in lines if pred(l)]

# raised by a test that can't run here; it isn't counted
class Skip(Exception):
    pass

def test(fn):
    name = fn.__name__
    if only and name not in only:
        return fn
    try:
        fn()
        results.append((name, True, ''))
        print(f'PASS {name}')
    except Skip as e:
        print(f'SKIP {name}: {e}')
    except AssertionError as e:
        results.append((name, False, str(e)))
        print(f'FAIL {name}: {e}')
    except Exception as e:
        results.append((name, False, repr(e)))
        print(f'ERROR {name}: {e!r}')
        traceback.print_exc()
    return fn

def client(base, port=A, caps=None, **kw):
    return C(nick(base), port, caps=caps, **kw)

def drain(*cs, t=0.8):
    time.sleep(t)
    return [c.read(0.3) for c in cs]

def join(chan, *cs):
    for c in cs:
        c.send(f'JOIN {chan}')
    drain(*cs, t=1.2)

def alive(c):
    c.send('PING :still-here')
    return bool(find(c.read(1), lambda l: 'PONG' in l and 'still-here' in l))

def raw(port=A):
    s = socket.create_connection(('127.0.0.1', port))
    s.settimeout(0.2)
    return s

def raw_read(s, t=1.0):
    buf, end = b'', time.time() + t
    while time.time() < end:
        try:
            d = s.recv(65536)
            if not d:
                buf += b'\r\n<closed>'
                break
            buf += d
        except socket.timeout:
            pass
        except (ConnectionResetError, BrokenPipeError):
            buf += b'\r\n<closed>'
            break
    return buf.decode('utf-8', 'replace').split('\r\n')

def log_size():
    try:
        with open(LOG, 'rb') as f:
            return len(f.read())
    except (FileNotFoundError, IsADirectoryError):
        return 0

def log_since(pos):
    try:
        with open(LOG, 'rb') as f:
            return f.read()[pos:].decode('utf-8', 'replace')
    except (FileNotFoundError, IsADirectoryError):
        return ''

def ls_caps():
    c = client('ls', caps=[])
    c.send('CAP LS 302')
    caps = {}
    for l in c.read(1):
        if ' CAP ' in l and ' LS ' in l:
            for tok in l.split(' :', 1)[1].split():
                k, _, v = tok.partition('=')
                caps[k] = v
    return caps

# true if a line read by a client was valid UTF-8
def valid_utf8(line):
    return not re.search('[\udc80-\udcff]', line)

# a fake JELP server, fake.test (SID 9), linked to a.test
class Fake:
    def __init__(s, port=A, desc=b'fake server'):
        s.sock = raw(port)
        s.buf, s.log = b'', []
        s.send(b'SERVER 9 fake.test 22.00 13.40 %d :%s' % (int(time.time()), desc),
               'PASS test')
        s.ready = s.wait(lambda l: l in ('READY', '<closed>'), 10) == 'READY'
        if s.ready:
            s.send('READY')     # ask for a.test's burst

    def send(s, *lines):
        s.sock.sendall(b''.join(
            (l if isinstance(l, bytes) else l.encode()) + b'\r\n' for l in lines))

    def read(s, t=0.5):
        out, end = [], time.time() + t
        while time.time() < end and '<closed>' not in s.log:
            try:
                d = s.sock.recv(65536)
                if not d:
                    out.append('<closed>')
                    break
                s.buf += d
            except socket.timeout:
                pass
            except (ConnectionResetError, BrokenPipeError):
                out.append('<closed>')
                break
            while b'\r\n' in s.buf:
                l, s.buf = s.buf.split(b'\r\n', 1)
                l = l.decode('utf-8', 'surrogateescape')
                if cmd_of(l) == 'PING':
                    s.pong(l)
                    continue
                out.append(l)
        s.log += out
        return out

    def pong(s, ping):
        s.send(':9 PONG ' + ' '.join(params_of(ping)))

    def wait(s, pred, t=5):
        end = time.time() + t
        while time.time() < end and '<closed>' not in s.log:
            for l in s.read(0.3):
                if pred(l):
                    return l
        return None

    # the UID a.test gave a user, from its burst
    def uid(s, nick):
        s.read(1)
        uids = [params_of(l)[0] for l in s.log
                if cmd_of(l) == 'UID' and params_of(l)[3] == nick]
        assert uids, f'no UID for {nick} in the burst'
        return uids[0]

    def close(s):
        s.sock.close()
        time.sleep(1)       # let a.test notice

# a fake TS6 server, fake6.test (SID 9ZZ), linked to a.test. with
# name='services6.test' it is linked as atheme, so it counts as services.
class Fake6(Fake):
    def __init__(s, port=A_TS6, name='fake6.test', sid='9ZZ'):
        s.sock = raw(port)
        s.buf, s.log = b'', []
        s.name, s.sid = name, sid
        s.send(f'PASS test TS 6 :{sid}',
               'CAPAB :QS EX CHW IE KLN KNOCK TB UNKLN CLUSTER ENCAP SERVICES '
               'RSFNC SAVE EUID EOPMOD BAN MLOCK',
               f'SERVER {name} 1 :fake ts6',
               f'SVINFO 6 6 0 :{int(time.time())}')
        s.ready = s.wait(lambda l: cmd_of(l) in ('SVINFO', 'ERROR')
                         or l == '<closed>', 10)
        s.ready = s.ready and cmd_of(s.ready) == 'SVINFO'
        s.read(1)           # the burst

    def pong(s, ping):
        source = ping[1:].split(' ')[0] if ping.startswith(':') else None
        s.send(f':{s.sid} PONG {s.name} :{source or params_of(ping)[0]}')

    # the TS6 UID a.test gave a user, from its burst or a later EUID
    def uid(s, nick):
        euid = lambda l: cmd_of(l) == 'EUID' and params_of(l)[0] == nick
        l = (find(s.log, euid) or [s.wait(euid)])[0]
        assert l, f'no EUID for {nick}'
        return params_of(l)[7]

__all__ = [n for n in dir() if not n.startswith('__')]
