#!/usr/bin/env python3
# Integration tests for juno, mostly for IRCv3 features. They need two juno
# servers linked with JELP; test/run.sh sets them up and runs this. Some tests
# link fake servers to the first: fake.test (JELP) and fake6.test (TS6).
#
# environment:
#   JUNO_TEST_A     client port of the first server (a.test)
#   JUNO_TEST_B     client port of the second server (b.test)
#   JUNO_TEST_A_TS6 TS6 port of the first server
#   JUNO_TEST_A_SSL TLS client port of the first server (optional)
#   JUNO_TEST_SSL_DIR  directory with client.pem and client.key (optional)
#   JUNO_TEST_A_WS  WebSocket port of the first server
#   JUNO_TEST_A_WSS WebSocket TLS port of the first server (optional)
#   JUNO_TEST_B_WS  WebSocket port of the second server, which trusts no proxy
#   JUNO_TEST_LOG   log file of the first server
#
# usage: ircv3.py [--wait-link] [test name ...]
import os, re, ssl, sys, time, socket, hashlib, itertools, traceback

# lines are decoded with surrogateescape, so invalid UTF-8 can be detected
sys.stdout.reconfigure(errors='backslashreplace')

A = int(os.environ.get('JUNO_TEST_A', 16667))
B = int(os.environ.get('JUNO_TEST_B', 26667))
A_TS6 = int(os.environ.get('JUNO_TEST_A_TS6', 16668))
A_SSL = int(os.environ.get('JUNO_TEST_A_SSL') or 0)
SSL_DIR = os.environ.get('JUNO_TEST_SSL_DIR', '')
A_WS = int(os.environ.get('JUNO_TEST_A_WS') or 0)
A_WSS = int(os.environ.get('JUNO_TEST_A_WSS') or 0)
B_WS = int(os.environ.get('JUNO_TEST_B_WS') or 0)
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

# wait for the servers to be linked
def linked(port, name, n='linkwait'):
    try:
        c = C(n, port)
        c.send('LINKS')
        return any(name in l for l in c.read(1.5))
    except Exception:
        return False

if '--wait-link' in sys.argv:
    end = time.time() + 30
    links = [(A, 'b.test')]
    if os.environ.get('JUNO_TEST_E'):
        links.append((int(os.environ['JUNO_TEST_C']), 'e.test'))
    while time.time() < end:
        links = [l for l in links if not linked(*l)]
        if not links:
            sys.exit(0)
        time.sleep(1)
    sys.exit('servers did not link')

_n = itertools.count()
results = []
only = set(sys.argv[1:])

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

CAPS = ls_caps()

@test
def cap_ls_advertises_expected():
    want = ['message-tags', 'server-time', 'echo-message', 'account-tag',
            'batch', 'labeled-response', 'setname', 'standard-replies']
    missing = [w for w in want if w not in CAPS]
    assert not missing, f'missing caps {missing}; LS={sorted(CAPS)}'
    assert 'name' not in CAPS, 'bogus cap "name" advertised'

@test
def isupport_tokens():
    c = client('isup', caps=[])
    c.send('VERSION')
    lines = c.read(1)
    toks = set()
    for l in find(lines, lambda l: ' 005 ' in l):
        toks.update(t.split('=')[0] for t in strip_tags(l).split(' :')[0].split()[3:])
    for t in ['UTF8ONLY', 'BOT']:
        assert t in toks, f'{t} missing from ISUPPORT: {sorted(toks)}'

# --- draft/extended-isupport ---

EI = 'draft/extended-isupport'

# the 005s in lines. if batched, each must be in a draft/isupport batch which
# has nothing else in it; otherwise, none may be.
def isupport_lines(lines, batched):
    isup = find(lines, lambda l: cmd_of(l) == '005')
    assert isup, f'no 005: {lines}'
    if not batched:
        assert not find(lines, lambda l: 'draft/isupport' in l), \
            f'draft/isupport batch sent: {lines}'
        assert not find(isup, lambda l: 'batch' in tags_of(l)), \
            f'005 in a batch: {isup}'
        return isup
    open_ = {}
    for l in lines:
        c, p, ref = cmd_of(l), params_of(l), tags_of(l).get('batch')
        if c == 'BATCH' and p[0][0] == '+' and p[1:2] == ['draft/isupport']:
            open_[p[0][1:]] = 0
        elif c == 'BATCH' and p[0][0] == '-' and p[0][1:] in open_:
            assert open_.pop(p[0][1:]), f'empty draft/isupport batch: {lines}'
        elif ref in open_:
            assert c == '005', f'{c} in a draft/isupport batch: {l}'
            open_[ref] += 1
        else:
            assert c != '005', f'005 outside a draft/isupport batch: {l}'
    assert not open_, f'draft/isupport batch not ended: {lines}'
    return isup

def isupport_toks(isup):
    toks = {}
    for l in isup:
        for t in params_of(l)[1:-1]:
            k, _, v = t.partition('=')
            toks[k] = v
    return toks

# a connection which requests caps (one CAP REQ each), sends ISUPPORT, and
# then registers. returns its nick and what it read before and after NICK.
def isupport_prereg(*reqs):
    s, n = raw(), nick('ip')
    s.sendall(b'CAP LS 302\r\n')
    for r in reqs:
        s.sendall(f'CAP REQ :{r}\r\n'.encode())
    acks = find(raw_read(s, 0.8), lambda l: ' ACK ' in l)
    assert len(acks) == len(reqs), f'not acknowledged: {reqs}'
    s.sendall(b'ISUPPORT\r\n')
    before = raw_read(s, 1)
    s.sendall(f'NICK {n}\r\nUSER u 0 * :r\r\nCAP END\r\n'.encode())
    after = raw_read(s, 2)
    s.close()
    return n, before, after

@test
def isupport_command():
    assert EI in CAPS, f'{EI} not offered: {sorted(CAPS)}'
    for caps, batched in (([], False), (['batch'], False), ([EI], False),
                          (['batch', EI], True)):
        c = client('ic', A, caps=caps)
        assert c.acked == caps, f'not acknowledged: {caps}'

        # at registration, in reply to ISUPPORT, and with VERSION
        reg = isupport_toks(isupport_lines(c.log, batched))
        assert 'CHANLIMIT' in reg and 'NETWORK' in reg, f'{caps}: {reg}'
        c.send('ISUPPORT')
        isup = isupport_lines(c.read(1), batched)
        assert isupport_toks(isup) == reg, f'{caps}: ISUPPORT differs'
        assert all(params_of(l)[0] == c.nick for l in isup), isup
        c.send('VERSION')
        isupport_lines(c.read(1), batched)

@test
def isupport_before_registration():
    # in either order, and with the caps in separate requests
    for reqs, batched in (([EI], False), (['batch', EI], True),
                          ([EI, 'batch'], True)):
        n, before, after = isupport_prereg(*reqs)
        isup = isupport_lines(before, batched)
        assert all(params_of(l)[0] == '*' for l in isup), isup
        early = isupport_toks(isup)
        assert 'NETWORK' in early and 'NICKLEN' in early, f'{reqs}: {early}'

        # the class isn't known yet, so CHANLIMIT and MONITOR come at
        # registration, with the rest of the list
        assert 'CHANLIMIT' not in early and 'MONITOR' not in early, early
        assert find(after, lambda l: cmd_of(l) == '001'), f'no 001: {after}'
        isup = isupport_lines(after, batched)
        assert all(params_of(l)[0] == n for l in isup), isup
        full = isupport_toks(isup)
        assert 'CHANLIMIT' in full and 'MONITOR' in full, f'{reqs}: {full}'
        assert set(early) <= set(full), f'missing: {set(early) - set(full)}'

@test
def isupport_before_registration_needs_cap():
    s = raw()
    s.sendall(b'CAP LS 302\r\nCAP REQ :batch\r\nISUPPORT\r\n')
    lines = raw_read(s, 1)
    s.close()
    assert not find(lines, lambda l: cmd_of(l) == '005'), f'005 sent: {lines}'
    assert find(lines, lambda l: cmd_of(l) == '421' and 'ISUPPORT' in l), \
        f'no 421: {lines}'

@test
def isupport_labeled():
    # the draft/isupport batch is nested in the labeled-response batch
    c = client('il', A, caps=['batch', EI, 'labeled-response', 'message-tags'])
    c.send('@label=isup ISUPPORT')
    lines = c.read(1)
    isupport_lines(lines, True)
    start = find(lines, lambda l: tags_of(l).get('label') == 'isup')
    assert start and 'labeled-response' in start[0], f'not labeled: {lines}'
    ref = params_of(start[0])[0][1:]
    inner = find(lines, lambda l: 'draft/isupport' in l)
    assert inner and tags_of(inner[0]).get('batch') == ref, \
        f'not nested: {lines}'

def privmsg_scenario(cmdline_tags='+example=a\\sb;+draft/react=lol', text='hello world'):
    a = client('pa', A, caps=ALL)
    b = client('pb', A, caps=[])
    c = client('pc', B, caps=ALL)
    d = client('pd', B)
    ch = f'#t{next(_n)}'
    join(ch, a, b, c, d)
    a.send(f'@{cmdline_tags} PRIVMSG {ch} :{text}')
    la, lb, lc, ld = drain(a, b, c, d, t=1.5)
    return ch, (a, b, c, d), (la, lb, lc, ld)

@test
def channel_privmsg_tags_and_msgid():
    ch, _, (la, lb, lc, ld) = privmsg_scenario()
    pa = find(la, lambda l: 'PRIVMSG' in l)
    pb = find(lb, lambda l: 'PRIVMSG' in l)
    pc = find(lc, lambda l: 'PRIVMSG' in l)
    pd = find(ld, lambda l: 'PRIVMSG' in l)
    assert pa and pb and pc and pd, f'not delivered everywhere: {pa} {pb} {pc} {pd}'
    ta, tc = tags_of(pa[0]), tags_of(pc[0])
    assert 'msgid' in ta and 'msgid' in tc, f'msgid missing {pa} {pc}'
    assert ta['msgid'] == tc['msgid'], f'msgid differs: echo {ta["msgid"]} vs remote {tc["msgid"]}'
    assert ta.get('+example') == 'a\\sb' and tc.get('+example') == 'a\\sb', f'client tag not relayed: {pa} {pc}'
    assert tc.get('+draft/react') == 'lol', f'client tag not relayed remotely: {pc}'
    assert 'time' in ta and 'time' in tc, f'time missing: {pa} {pc}'
    assert re.match(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$', ta['time']), ta['time']
    assert not pb[0].startswith('@') and not pd[0].startswith('@'), f'tags sent to non-tag clients: {pb} {pd}'

@test
def client_cannot_spoof_server_tags():
    a = client('sa', A, caps=ALL)
    c = client('sc', B, caps=ALL)
    e = client('se', A, caps=ALL)
    a.send(f'@msgid=SPOOF;account=admin;time=2000-01-01T00:00:00.000Z;batch=x;+ok=1 PRIVMSG {c.nick} :hi')
    a.send(f'@msgid=SPOOF;account=admin;time=2000-01-01T00:00:00.000Z;batch=x;+ok=1 PRIVMSG {e.nick} :hi')
    la, lc, le = drain(a, c, e, t=1.2)
    for who, ls in (('remote', lc), ('local', le), ('echo', la)):
        p = find(ls, lambda l: 'PRIVMSG' in l)
        assert p, f'{who} did not get message: {ls}'
        for l in p:
            t = tags_of(l)
            assert t.get('msgid') != 'SPOOF', f'{who}: spoofed msgid relayed: {l}'
            assert 'account' not in t, f'{who}: spoofed account relayed: {l}'
            assert not t.get('time', '').startswith('2000'), f'{who}: spoofed time: {l}'
            assert 'batch' not in t, f'{who}: spoofed batch: {l}'
            assert t.get('+ok') == '1', f'{who}: client tag lost: {l}'

@test
def echo_privmsg_to_remote_user():
    a = client('ea', A, caps=ALL)
    c = client('ec', B, caps=ALL)
    a.send(f'PRIVMSG {c.nick} :yo')
    la, lc = drain(a, c, t=1.2)
    pa = find(la, lambda l: 'PRIVMSG' in l)
    pc = find(lc, lambda l: 'PRIVMSG' in l)
    assert pc, 'remote user did not receive'
    assert pa, f'no echo for message to remote user: {la}'
    assert tags_of(pa[0]).get('msgid') == tags_of(pc[0]).get('msgid'), f'{pa} vs {pc}'

@test
def tagmsg_channel_local_and_remote():
    a = client('ta', A, caps=ALL)
    b = client('tb', A, caps=[])
    c = client('tc', B, caps=ALL)
    d = client('td', B, caps=['echo-message'])
    ch = f'#tag{next(_n)}'
    join(ch, a, b, c, d)
    a.send(f'@+typing=active TAGMSG {ch}')
    la, lb, lc, ld = drain(a, b, c, d, t=1.5)
    assert find(la, lambda l: 'TAGMSG' in l), f'no TAGMSG echo: {la}'
    assert not find(lb, lambda l: 'TAGMSG' in l), f'TAGMSG to non-tags client: {lb}'
    pc = find(lc, lambda l: 'TAGMSG' in l)
    assert pc, f'remote member did not get TAGMSG: {lc}'
    assert tags_of(pc[0]).get('+typing') == 'active', pc
    assert not find(ld, lambda l: 'TAGMSG' in l), f'TAGMSG to remote non-tags client: {ld}'

@test
def tagmsg_remote_user():
    a = client('tu', A, caps=ALL)
    c = client('tv', B, caps=ALL)
    a.send(f'@+typing=active TAGMSG {c.nick}')
    la, lc = drain(a, c, t=1.2)
    pc = find(lc, lambda l: 'TAGMSG' in l)
    assert pc and tags_of(pc[0]).get('+typing') == 'active', f'remote TAGMSG: {lc}'
    assert find(la, lambda l: 'TAGMSG' in l), f'no echo: {la}'

# client-only tag names outside the grammar, '+' [ vendor '/' ] key_name, are
# dropped; the rest of the message is still relayed
@test
def tagmsg_invalid_client_tag_names_dropped():
    a = client('ia', A, caps=ALL)
    e = client('ie', A, caps=ALL)
    c = client('ic', B, caps=ALL)
    ch = f'#inv{next(_n)}'
    join(ch, a, e, c)
    bad = ['+bad!name', '+under_score', '+a/b/c', '+/novendor', '+novalue/',
           '+comé', '+x,y']
    a.send('@' + ';'.join(f'{k}=1' for k in bad) +
           f';+typing=active;+example.com/ok-1=2 TAGMSG {ch}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        p = find(ls, lambda l: cmd_of(l) == 'TAGMSG')
        assert p, f'{who} did not get the TAGMSG: {ls}'
        t = tags_of(p[0])
        assert not [k for k in t if k in bad], f'{who}: invalid tag relayed: {p[0]}'
        assert t.get('+typing') == 'active' and t.get('+example.com/ok-1') == '2', \
            f'{who}: valid tag lost: {p[0]}'

    # with nothing valid left, the TAGMSG would be empty, so it isn't sent
    a.send(f'@+bad!name=1;+under_score TAGMSG {ch}')
    a.send(f'@+a/b/c TAGMSG {c.nick}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        assert not find(ls, lambda l: cmd_of(l) == 'TAGMSG'), \
            f'{who}: TAGMSG with only invalid tags sent: {ls}'

@test
def numerics_have_no_msgid():
    a = client('nm', A, caps=ALL)
    a.send('WHOIS ' + a.nick)
    la = a.read(1)
    n = find(la, lambda l: ' 311 ' in l)
    assert n, la
    assert 'msgid' not in tags_of(n[0]), f'msgid on numeric: {n[0]}'

@test
def no_tags_without_caps():
    d = client('nt', A)  # no CAP at all
    d.send('WHOIS ' + d.nick)
    ld = d.read(1)
    assert ld and not any(l.startswith('@') for l in ld), ld

@test
def labeled_response_ack_and_batch():
    a = client('la', A, caps=ALL)
    b = client('lb', A, caps=['message-tags'])
    # single response line: PONG
    a.send('@label=one PING :abc')
    l1 = a.read(1)
    pong = find(l1, lambda l: 'PONG' in l)
    assert pong and tags_of(pong[0]).get('label') == 'one', f'PING label: {l1}'
    # echo carries the label
    a.send(f'@label=two PRIVMSG {b.nick} :hi')
    l2 = a.read(1)
    e = find(l2, lambda l: 'PRIVMSG' in l)
    assert e and tags_of(e[0]).get('label') == 'two', f'echo label: {l2}'
    # receiver must not see label
    lb = b.read(0.5)
    assert all('label' not in tags_of(l) for l in lb), lb
    # multi-line response -> batch
    a.send(f'@label=three WHOIS {b.nick}')
    l3 = a.read(1)
    starts = find(l3, lambda l: ' BATCH +' in l or strip_tags(l).startswith('BATCH +') or ('BATCH' in l and 'labeled-response' in l))
    assert starts and tags_of(starts[0]).get('label') == 'three' and 'labeled-response' in starts[0], f'batch: {l3}'
    ref = re.search(r'BATCH \+(\S+)', starts[0]).group(1)
    inner = find(l3, lambda l: tags_of(l).get('batch') == ref)
    assert len(inner) >= 2, f'batched lines: {l3}'
    assert find(l3, lambda l: f'BATCH -{ref}' in l), f'no batch end: {l3}'
    # no response -> ACK (PONG from client produces nothing)
    a.send('@label=four PONG :x')
    l4 = a.read(1)
    ack = find(l4, lambda l: ' ACK' in l or strip_tags(l).startswith('ACK') or cmd_of(l) == 'ACK')
    assert ack and tags_of(ack[0]).get('label') == 'four', f'ACK: {l4}'

@test
def labeled_response_not_without_cap():
    a = client('ln', A, caps=['message-tags', 'batch'])
    a.send('@label=x PING :abc')
    l1 = a.read(1)
    assert all('label' not in tags_of(l) for l in l1), l1

@test
def labeled_response_empty_label_ignored():
    a = client('le', A, caps=ALL)
    a.send('@label= PING :abc')
    a.send('@label= PONG :abc')
    l1 = a.read(1)
    assert find(l1, lambda l: cmd_of(l) == 'PONG'), l1
    assert all('label' not in tags_of(l) for l in l1), f'empty label used: {l1}'
    assert not find(l1, lambda l: cmd_of(l) == 'ACK'), l1

@test
def setname_flow():
    a = client('na', A, caps=ALL)
    b = client('nb', A, caps=['setname'])
    x = client('nx', A, caps=[])
    c = client('nc', B, caps=['setname'])
    ch = f'#sn{next(_n)}'
    join(ch, a, b, x, c)
    a.send('SETNAME :Brand New Name')
    la, lb, lx, lc = drain(a, b, x, c, t=1.5)
    assert find(la, lambda l: 'SETNAME' in l and 'Brand New Name' in l), f'no SETNAME to self: {la}'
    assert find(lb, lambda l: 'SETNAME' in l), f'local cap member: {lb}'
    assert not find(lx, lambda l: 'SETNAME' in l), f'non-cap member got SETNAME: {lx}'
    assert find(lc, lambda l: 'SETNAME' in l and a.nick in l), f'remote cap member: {lc}'
    c.send(f'WHOIS {a.nick}')
    w = c.read(1)
    assert find(w, lambda l: ' 311 ' in l and 'Brand New Name' in l), f'remote WHOIS realname: {w}'

@test
def setname_too_long_fails():
    a = client('nl', A, caps=ALL)
    a.send('SETNAME :' + 'x' * 600)
    la = a.read(1)
    assert find(la, lambda l: 'FAIL SETNAME INVALID_REALNAME' in l), la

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
def bot_mode():
    bot = client('bot', A, caps=ALL)
    a = client('bw', A, caps=ALL)
    c = client('bc', B, caps=ALL)
    bot.send(f'MODE {bot.nick} +B')
    drain(bot)
    join(f'#bot{next(_n)}', bot, a)  # users are +i; WHO needs a shared channel
    bot.send(f'PRIVMSG {a.nick} :beep')
    bot.send(f'PRIVMSG {c.nick} :beep')
    la, lc = drain(a, c, t=1.2)
    p = find(la, lambda l: 'PRIVMSG' in l)
    assert p and 'bot' in tags_of(p[0]), f'no bot tag locally: {p}'
    p = find(lc, lambda l: 'PRIVMSG' in l)
    assert p and 'bot' in tags_of(p[0]), f'no bot tag remotely: {p}'
    a.send(f'WHOIS {bot.nick}')
    w = a.read(1)
    assert find(w, lambda l: ' 335 ' in l), f'no RPL_WHOISBOT: {w}'
    a.send(f'WHO {bot.nick}')
    w = a.read(1)
    r = find(w, lambda l: ' 352 ' in l)
    assert r and 'B' in strip_tags(r[0]).split(' ')[8], f'no B in WHO flags: {r}'

@test
def standard_replies_fallback_without_cap():
    a = client('sr', A, caps=[])
    a.send('SETNAME :' + 'y' * 600)
    la = a.read(1)
    assert not find(la, lambda l: cmd_of(l) in ('FAIL', 'WARN', 'NOTE')), f'FAIL sent to non-cap client: {la}'

@test
def time_tag_on_other_messages():
    a = client('ti', A, caps=['server-time'])
    b = client('tj', A, caps=[])
    ch = f'#ti{next(_n)}'
    join(ch, a)
    b.send(f'JOIN {ch}')
    la = drain(a)[0]
    j = find(la, lambda l: 'JOIN' in l)
    assert j and 'time' in tags_of(j[0]), f'no time on JOIN for server-time client: {la}'

@test
def message_tags_parsing_escapes():
    a = client('pe', A, caps=ALL)
    b = client('pf', A, caps=ALL)
    a.send(f'@+v=a\\:b\\sc\\\\d\\r\\n;+empty=;+bare PRIVMSG {b.nick} :x')
    lb = drain(b)[0]
    p = find(lb, lambda l: 'PRIVMSG' in l)
    assert p, lb
    t = tags_of(p[0])
    assert t.get('+v') == 'a\\:b\\sc\\\\d\\r\\n', f'escape roundtrip: {p[0]}'
    assert '+bare' in t, p[0]
    assert ';;' not in p[0].split(' ')[0] and not p[0].split(' ')[0].endswith(';'), p[0]

@test
def tagmsg_without_message_tags_cap():
    a = client('tw', A, caps=['echo-message'])
    b = client('tx', A, caps=ALL)
    a.send(f'@+typing=active TAGMSG {b.nick}')
    lb = drain(b)[0]
    assert not find(lb, lambda l: 'TAGMSG' in l), f'TAGMSG from non-message-tags client relayed: {lb}'

@test
def batch_not_sent_without_cap():
    # covered indirectly: no BATCH lines to non-batch clients during labeled WHOIS
    a = client('bn', A, caps=['labeled-response', 'message-tags'])
    a.send(f'@label=z WHOIS {a.nick}')
    la = a.read(1)
    assert not find(la, lambda l: cmd_of(l) == 'BATCH'), la

# --- message tags size limit ---

@test
def tags_up_to_4094_bytes_accepted():
    a = client('tl', A, caps=ALL)
    b = client('tm', A, caps=ALL)
    # tag data = '+a=' + 4091 bytes = 4094, longer than the 2048 line limit
    a.send(f'@+a={"x" * 4091} PRIVMSG {b.nick} :hi')
    lb = drain(b)[0]
    p = find(lb, lambda l: cmd_of(l) == 'PRIVMSG')
    assert p, f'legal tag data not delivered: {[l[:80] for l in lb]}'
    assert tags_of(p[0]).get('+a') == 'x' * 4091, 'client tag altered'
    assert alive(a), 'sender was disconnected'

@test
def tags_over_4094_bytes_rejected_with_417():
    a = client('tn', A, caps=ALL)
    b = client('to', A, caps=ALL)
    a.send(f'@+a={"x" * 4092} PRIVMSG {b.nick} :hi')
    la, lb = drain(a, b)
    assert find(la, lambda l: ' 417 ' in l), f'no 417: {[l[:80] for l in la]}'
    assert not find(lb, lambda l: cmd_of(l) == 'PRIVMSG'), 'over-limit message delivered'
    assert alive(a), 'sender was disconnected instead of getting 417'

@test
def tags_unbounded_line_still_disconnects():
    s = raw()
    s.sendall(b'NICK huge' + str(next(_n)).encode() + b'\r\nUSER u 0 * :r\r\n')
    raw_read(s, 1.0)
    try:
        for _ in range(20):                 # no newline ever
            s.sendall(b'@+a=' + b'x' * 1000)
    except (ConnectionResetError, BrokenPipeError):
        pass
    lines = raw_read(s, 1.5)
    assert find(lines, lambda l: l.startswith('ERROR') or l == '<closed>'), \
        f'no disconnect: {lines[-3:]}'

@test
def message_part_still_limited():
    a = client('tp', A, caps=ALL)
    a.send(f'@+a=b PRIVMSG x :{"y" * 3000}')
    la = a.read(1.5)
    assert find(la, lambda l: cmd_of(l) == 'ERROR'), f'long message part not limited: {la}'

@test
def tag_section_ends_like_the_parser():
    # NUL and CR are dropped, and a tab ends the tags like a space does, so
    # neither can make room for a longer message part
    for line in (b'@' + b'\0' * 3000 + b' PRIVMSG x :' + b'y' * 3000,
                 b'@+a=b\tPRIVMSG\tx\t:' + b'y' * 3000):
        a = client('tr', A, caps=ALL)
        a.send(line)
        la = a.read(1.5)
        assert find(la, lambda l: cmd_of(l) == 'ERROR'), \
            f'long message part not limited: {line[:12]}: {la}'

# --- CAP negotiation ---

def cap_list(c):
    c.send('CAP LIST')
    l = c.wait(' LIST ')
    return set(l.split(' :', 1)[1].split())

@test
def cap_req_left_to_right():
    c = client('cl', A, caps=['multi-prefix'])
    c.send('CAP REQ :-echo-message echo-message')
    assert ' ACK ' in c.wait(' CAP ')
    assert 'echo-message' in cap_list(c), 'last instruction should win (enable)'
    c.send('CAP REQ :echo-message -echo-message')
    assert ' ACK ' in c.wait(' CAP ')
    assert 'echo-message' not in cap_list(c), 'last instruction should win (disable)'

@test
def cap_req_case_sensitive():
    c = client('cc', A, caps=[])
    c.send('CAP REQ :MULTI-PREFIX')
    l = c.wait(' CAP ')
    assert ' NAK ' in l, l
    assert 'multi-prefix' not in cap_list(c)

@test
def cap_invalid_subcommand_echoes_original():
    c = client('ci', A, caps=[])
    c.send('CAP FooBar')
    l = c.wait(' 410 ')
    assert ' FooBar ' in l, l

@test
def cap_ls_stores_highest_version():
    s = raw()
    s.sendall(b'CAP LS 301\r\n')
    raw_read(s, 0.6)
    s.sendall(b'CAP LS 302\r\nCAP LIST\r\n')
    lines = raw_read(s, 0.8)
    lst = find(lines, lambda l: ' LIST ' in l)
    assert lst and 'cap-notify' in lst[0], f'302 not stored: {lines}'

@test
def cap_after_registration_no_suspend():
    c = client('cs', A, caps=[])
    c.send('CAP LS 302')
    c.wait(' LS ')
    # the connection must keep working without CAP END
    assert alive(c)

@test
def cap_new_del_use_nick_and_reach_negotiating_clients():
    w = client('cw', A, caps=['setname'])         # CAP LS 302 => cap-notify
    o = client('co', A, caps=[])
    o.send('OPER admin test')
    o.wait(' 381 ')
    # a client still negotiating (no CAP END)
    s = raw()
    s.sendall(b'CAP LS 302\r\nNICK neg' + str(next(_n)).encode() + b'\r\nUSER u 0 * :r\r\n')
    raw_read(s, 0.8)
    try:
        o.send('MODUNLOAD Setname')
        lw = drain(w, t=1.5)[0]
        dels = find(lw, lambda l: ' DEL ' in l)
        assert dels, f'no CAP DEL: {lw}'
        assert params_of(dels[0])[0] == w.nick, f'CAP DEL target should be nick: {dels[0]}'
        assert 'setname' not in cap_list(w), 'setname still enabled after DEL'
        neg = raw_read(s, 0.5)
        assert find(neg, lambda l: ' DEL ' in l and 'setname' in l), f'negotiating client got no DEL: {neg}'
    finally:
        o.send('MODLOAD Setname')
    lw = drain(w, t=1.5)[0]
    new = find(lw, lambda l: ' NEW ' in l)
    assert new and params_of(new[0])[0] == w.nick and 'setname' in new[0], f'CAP NEW: {lw}'
    neg = raw_read(s, 0.5)
    assert find(neg, lambda l: ' NEW ' in l and 'setname' in l), f'negotiating client got no NEW: {neg}'

# the lines of a CAP LS or LIST reply, up to the one without *
def cap_reply(c, subcmd):
    lines, end = [], time.time() + 5
    while time.time() < end:
        for l in c.read(0.3):
            p = params_of(l)
            if cmd_of(l) == 'CAP' and p[1] == subcmd:
                lines.append(l)
                if len(p) == 3:     # no *
                    return lines
    raise Exception(f'{c.nick}: no end to CAP {subcmd}: {lines}')

# the caps in a CAP LS or LIST reply which had to be split
def split_caps(lines, subcmd):
    assert len(lines) > 1, f'CAP {subcmd} not split: {lines}'
    for l in lines:
        n = len(l.encode('utf-8', 'surrogateescape')) + 2
        assert n <= 512, f'CAP {subcmd} line is {n} bytes: {l}'
    caps = [t for l in lines for t in params_of(l)[-1].split()]
    dup = {t for t in caps if caps.count(t) > 1}
    assert not dup, f'CAP {subcmd} repeats {dup}: {lines}'
    return caps

@test
def cap_ls_and_list_split_long_replies():
    o = client('co', A, caps=[])
    o.send('OPER admin test')
    o.wait(' 381 ')
    o.send('MODLOAD CapTest')
    o.read(1.5)
    dummies = {f'juno.test/dummy-{n:02d}' for n in range(1, 41)}
    try:
        c = client('cx', A, caps=[])

        # 302: split, with values
        c.send('CAP LS 302')
        ls = dict(t.partition('=')[::2]
                  for t in split_caps(cap_reply(c, 'LS'), 'LS'))
        missing = dummies - set(ls)
        assert not missing, f'CAP LS is missing {sorted(missing)}'
        assert 'message-tags' in ls, f'CAP LS lost the real caps: {sorted(ls)}'
        assert ls['juno.test/dummy-10'] == 'value10' and \
            ls['juno.test/dummy-01'] == '', f'CAP LS values: {ls}'

        # before 302: one line, without values
        c.send('CAP LS')
        ls = cap_reply(c, 'LS')
        assert len(ls) == 1 and ' * ' not in ls[0], f'CAP LS without 302 split: {ls}'
        assert dummies <= set(params_of(ls[0])[-1].split()), \
            f'CAP LS without 302 is missing caps: {ls}'

        # LIST is split the same way
        names = sorted(dummies)
        for i in range(0, len(names), 10):
            c.send('CAP REQ :' + ' '.join(names[i:i + 10]))
            assert ' ACK ' in c.wait(' CAP '), f'REQ {names[i:i + 10]} refused'
        c.send('CAP LIST')
        got = set(split_caps(cap_reply(c, 'LIST'), 'LIST'))
        want = dummies | {'cap-notify'}
        assert got == want, f'CAP LIST: extra {got - want}, missing {want - got}'
    finally:
        o.send('MODUNLOAD CapTest')
        o.read(1.5)
    left = dummies & set(ls_caps())
    assert not left, f'CapTest caps still advertised after unload: {sorted(left)}'

# --- MONITOR ---

@test
def monitor_isupport_and_duplicates():
    c = client('ma', A, caps=[])
    c.send('VERSION')
    lines = c.read(1)
    assert find(lines, lambda l: ' 005 ' in l and 'MONITOR' in l), 'MONITOR token missing'
    t = nick('mt')
    c.send(f'MONITOR + {t},{t}')
    c.read(0.5)
    c.send('MONITOR L')
    lst = find(c.read(0.8), lambda l: ' 732 ' in l)
    assert lst and lst[0].split(' :', 1)[1].lower().split(',').count(t.lower()) == 1, lst

@test
def monitor_skips_empty_targets():
    c = client('me', A, caps=[])
    t1, t2 = nick('mt'), nick('mt')
    c.send(f'MONITOR + {t1},,{t2},')
    c.read(0.5)
    c.send('MONITOR L')
    lst = find(c.read(0.8), lambda l: ' 732 ' in l)
    got = ','.join(l.split(' :', 1)[1] for l in lst).lower().split(',')
    assert sorted(got) == sorted([t1.lower(), t2.lower()]), lst

@test
def info_and_lusers_numerics():
    c = client('in', A, caps=[])
    c.send('INFO')
    lines = c.read(1.5)
    info = find(lines, lambda l: cmd_of(l) in ('371', '372'))
    assert info and all(cmd_of(l) == '371' for l in info), \
        f'INFO lines should be RPL_INFO (371), not RPL_MOTD (372): {info[:3]}'
    end = find(lines, lambda l: cmd_of(l) == '374')
    assert end and params_of(end[0])[1:] == ['End of INFO list'], end
    c.send('LUSERS')
    me = find(c.read(1), lambda l: cmd_of(l) == '255')
    assert me and len(params_of(me[0])) == 2 \
        and params_of(me[0])[1].startswith('I have '), me

@test
def monitor_quit_is_offline_and_remove_is_per_user():
    tn = nick('mq')
    w1 = client('mw', A, caps=[])
    w2 = client('mw', A, caps=[])
    w3 = client('mw', B, caps=[])
    for w in (w1, w2, w3):
        w.send(f'MONITOR + {tn}')
    drain(w1, w2, w3)
    t = C(tn, A)
    l1, l2, l3 = drain(w1, w2, w3, t=1.2)
    for l in (l1, l2, l3):
        assert find(l, lambda x: ' 730 ' in x and tn in x), f'no 730 on signon: {l}'
    w1.send(f'MONITOR - {tn}')
    w1.read(0.3)
    t.send('QUIT :bye')
    l1, l2, l3 = drain(w1, w2, w3, t=1.2)
    assert not find(l1, lambda x: ' 73' in x and tn in x), f'removed watcher still notified: {l1}'
    off = find(l2, lambda x: ' 731 ' in x)
    assert off and off[0].split(' :', 1)[1] == tn, f'quit should be 731 with nick only: {l2}'
    assert not find(l2, lambda x: ' 730 ' in x), f'quit sent 730: {l2}'
    assert find(l3, lambda x: ' 731 ' in x and tn in x), f'remote watcher: {l3}'

@test
def monitor_clear_stops_notifications():
    tn = nick('mc')
    w = client('mx', A, caps=[])
    w.send(f'MONITOR + {tn}')
    w.read(0.5)
    w.send('MONITOR C')
    w.read(0.3)
    t = C(tn, A)
    lw = drain(w, t=1.0)[0]
    assert not find(lw, lambda x: ' 730 ' in x), f'cleared list still notified: {lw}'

# --- INVITE ---

@test
def invite_nonexistent_channel():
    pos = log_size()
    i = client('ia', A, caps=[])
    t = client('ib', A, caps=[])
    ch = '#nochan' + str(next(_n))
    i.send(f'INVITE {t.nick} {ch}')
    li, lt = drain(i, t)
    assert find(li, lambda l: ' 341 ' in l), f'no RPL_INVITING: {li}'
    assert find(lt, lambda l: cmd_of(l) == 'INVITE' and ch in l), f'target got no INVITE: {lt}'
    assert 'exception' not in log_since(pos).lower(), 'exception logged'

@test
def invite_notify_local_members_no_remote_errors():
    pos = log_size()
    i = client('ic', A, caps=[])
    m = client('id', A, caps=['invite-notify'])
    r = client('ie', B, caps=['invite-notify'])
    t = client('if', A, caps=[])
    ch = '#inv' + str(next(_n))
    join(ch, i, m, r)
    i.send(f'INVITE {t.nick} {ch}')
    li, lm, lt = drain(i, m, t)
    assert find(lt, lambda l: cmd_of(l) == 'INVITE'), lt
    assert find(lm, lambda l: cmd_of(l) == 'INVITE' and t.nick in l), f'no invite-notify: {lm}'
    log = log_since(pos)
    assert 'nonlocal' not in log and 'exception' not in log.lower(), log[-500:]

# --- ECHO ---

@test
def echo_command_single_copy_same_msgid():
    a = client('ea', A, caps=ALL)
    b = client('eb', A, caps=ALL)
    c = client('ec', A, caps=['message-tags'])     # no echo-message
    ch = '#echo' + str(next(_n))
    join(ch, a, b, c)
    a.send(f'ECHO {ch} :hello')
    la, lb = drain(a, b)
    ea = find(la, lambda l: cmd_of(l) == 'PRIVMSG')
    eb = find(lb, lambda l: cmd_of(l) == 'PRIVMSG')
    assert len(ea) == 1, f'echo-message client should get one copy: {ea}'
    assert eb and tags_of(ea[0]).get('msgid') == tags_of(eb[0]).get('msgid'), (ea, eb)
    c.send(f'ECHO {ch} :again')
    lc = find(drain(c)[0], lambda l: cmd_of(l) == 'PRIVMSG' and 'again' in l)
    assert len(lc) == 1, f'ECHO without echo-message: {lc}'

# --- other fixes ---

@test
def lines_without_a_command_ignored():
    pos = log_size()
    a = client('nc', A, caps=ALL)
    a.send('@a=b')
    a.send(':x')
    assert alive(a)
    log = log_since(pos)
    assert 'uninitialized' not in log, log[-500:]

@test
def host_hiding_without_warning():
    pos = log_size()
    a = client('hx', A, caps=[])        # +x on connect
    a.send(f'MODE {a.nick} -x')
    a.read(1)
    a.send(f'MODE {a.nick} +x')
    la = a.read(1)
    assert find(la, lambda l: ' 396 ' in l), f'no RPL_HOSTHIDDEN: {la}'
    log = log_since(pos)
    assert 'Redundant argument' not in log, log[-500:]

@test
def no_self_notifications_before_welcome():
    # the host is cloaked during registration (automodes +x). the client is
    # told with RPL_HOSTHIDDEN after the welcome, not with CHGHOST before it.
    a = client('hw', A, caps=['chghost', 'account-notify'])
    welcome = next(i for i, l in enumerate(a.log) if ' 001 ' in l)
    early = [l for l in a.log[:welcome] if cmd_of(l) in ('CHGHOST', 'ACCOUNT')]
    assert not early, f'sent before the welcome: {early}'
    assert find(a.log[welcome:], lambda l: ' 396 ' in l), \
        f'no RPL_HOSTHIDDEN after the welcome: {a.log}'

@test
def channel_name_with_at_sign():
    a = client('ca', A, caps=[])
    b = client('cb', B, caps=[])
    ch = f'#at@chan{next(_n)}'
    join(ch, a, b)
    b.send(f'PRIVMSG {ch} :across')
    la = drain(a)[0]
    assert find(la, lambda l: cmd_of(l) == 'PRIVMSG' and 'across' in l), \
        f'message to a channel with @ not relayed: {la}'

# --- server links, with a fake JELP server ---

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

@test
def labeled_response_leaves_out_earlier_batches():
    # the end of a batch which started before a labeled command isn't put in
    # the labeled-response batch
    op = client('lo', A, caps=ALL)
    op.send('OPER admin test')
    ch = f'#lo{next(_n)}'
    join(ch, op)
    f = Fake()
    try:
        now = int(time.time())
        f.send(f':9 BURST {now}',       # no ENDBURST, so the netjoin stays open
               f':9 UID 9ac {now} + fakejoin u fake.host fake.host 127.0.0.9 :Fake',
               f':9ac JOIN {ch} {now}')
        lo = drain(op)[0]
        start = find(lo, lambda l: cmd_of(l) == 'BATCH' and 'netjoin' in l)
        assert start, f'no netjoin batch: {lo}'
        ref = re.search(r'BATCH \+(\S+)', start[0]).group(1)
        op.send('@label=sq SQUIT fake.test :bye')
        lo = drain(op)[0]
        end = find(lo, lambda l: cmd_of(l) == 'BATCH' and f'-{ref}' in l)
        assert end and 'batch' not in tags_of(end[0]), \
            f'netjoin end in the labeled batch: {lo}'
    finally:
        f.close()

@test
def sasl_reauthentication_sends_account():
    u = client('sa', A, caps=ALL)
    m = client('sm', A, caps=ALL)
    ch = f'#sa{next(_n)}'
    join(ch, u, m)
    f = Fake()
    try:
        uid = f.uid(u.nick)
        f.send(f':9 SASLSET a.test {uid} * * * newacct')
        lu, lm = drain(u, m)
        assert find(lm, lambda l: cmd_of(l) == 'ACCOUNT' and params_of(l) == ['newacct']), \
            f'member not told about the login: {lm}'
        assert find(lu, lambda l: cmd_of(l) == 'ACCOUNT'), f'user not told: {lu}'
        assert find(lu, lambda l: ' 900 ' in l), f'no RPL_LOGGEDIN: {lu}'
        f.send(f':9 SASLSET a.test {uid} * * * *')
        lm = drain(m)[0]
        assert find(lm, lambda l: cmd_of(l) == 'ACCOUNT' and params_of(l) == ['*']), \
            f'member not told about the logout: {lm}'
    finally:
        f.close()

@test
def forced_user_info_relayed():
    b = client('fu', B, caps=[])
    f = Fake()
    try:
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9ad {now} + fakehost u old.host old.host 127.0.0.9 :Fake',
               f':9 ENDBURST {now}',
               '@host=new.host :9 FUSERINFO 9ad')
        time.sleep(1)
        b.send('WHOIS fakehost')
        w = b.read(1.5)
        assert find(w, lambda l: ' 311 ' in l and 'new.host' in l), \
            f'FUSERINFO not relayed to b.test: {w}'
    finally:
        f.close()

@test
def setname_relayed_to_ts6():
    # a realname change relayed over JELP reaches TS6 servers
    b = client('st', B, caps=[])
    f = Fake6()
    try:
        assert f.ready, f'TS6 link failed: {f.log}'
        b.send('SETNAME :Relayed Name')
        l = f.wait(lambda l: 'SETNAME' in l)
        assert l and 'ENCAP * SETNAME :Relayed Name' in l, \
            f'SETNAME not relayed to TS6: {f.log[-5:]}'
    finally:
        f.close()

FP = 'ab' * 32      # a SHA-256 certificate fingerprint, in lowercase hex

def whois_certfp(c, n):
    c.send(f'WHOIS {n}')
    return find(c.read(1.5), lambda l: ' 276 ' in l)

@test
def certfp_from_ts6_in_whois_and_relayed():
    # ENCAP CERTFP is stored, shown to opers in WHOIS on both servers, and
    # sent to JELP servers after the UID in a burst
    oa = client('ca', A, caps=[])
    ob = client('cb', B, caps=[])
    nb = client('cn', B, caps=[])
    for o in (oa, ob):
        o.send('OPER admin test')
        o.wait(' 381 ')
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        n = nick('certts')
        now = int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZCFP001 * * :Cert',
                f':9ZZCFP001 ENCAP * CERTFP :{FP}')
        time.sleep(1)
        for o in (oa, ob):
            w = whois_certfp(o, n)
            assert w and w[0].endswith(f':has client certificate fingerprint {FP}'), \
                f'{o.nick}: no RPL_WHOISCERTFP: {w}'
        w = whois_certfp(nb, n)
        assert not w, f'RPL_WHOISCERTFP shown to a non-oper: {w}'
        f = Fake()
        try:
            f.read(1)
            uid = f.uid(n)
            ui = find(f.log, lambda l: cmd_of(l) == 'USERINFO'
                      and strip_tags(l).startswith(f':{uid} '))
            assert ui and tags_of(ui[0]).get('certfp') == FP, \
                f'no USERINFO certfp in the JELP burst: {ui}'
        finally:
            f.close()
    finally:
        f6.close()

@test
def certfp_from_jelp_bursted_to_ts6():
    # a certfp learned with USERINFO follows the user's EUID in a TS6 burst
    f = Fake()
    try:
        n = nick('certjelp')
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9cf {now} + {n} u fake.host fake.host 127.0.0.9 :Cert',
               f'@certfp={FP} :9cf USERINFO',
               f':9 ENDBURST {now}')
        time.sleep(1)
        f6 = Fake6()
        try:
            assert f6.ready, f'TS6 link failed: {f6.log}'
            f6.read(1)
            log = f6.log
            euid = [i for i, l in enumerate(log)
                    if cmd_of(l) == 'EUID' and params_of(l)[0] == n]
            assert euid, f'no EUID for {n}: {log}'
            uid6 = params_of(log[euid[0]])[7]
            cert = [i for i, l in enumerate(log)
                    if l == f':{uid6} ENCAP * CERTFP :{FP}']
            assert cert and cert[0] > euid[0], \
                f'no ENCAP CERTFP after the EUID: {log[euid[0]:]}'
        finally:
            f6.close()
    finally:
        f.close()

# --- SASL mechanisms ---

# link fake6.test with a SASL agent that offers these mechanisms
# (or doesn't say, if mechs is None)
def sasl_services(mechs='PLAIN,EXTERNAL'):
    f = Fake6()
    assert f.ready, f'TS6 link failed: {f.log}'
    now = int(time.time())
    f.send(f':9ZZ EUID SaslServ 1 {now} +S SaslServ services.fake6 0 9ZZAAAAAB '
           'services.fake6 * :SASL agent')
    if mechs is not None:
        f.send(f':9ZZ ENCAP * MECHLIST :{mechs}')
    time.sleep(1)
    return f

# start SASL on an unregistered raw connection, returning what it got
def sasl_start(s, mech):
    s.sendall(b'CAP LS 302\r\nNICK sx%d\r\nUSER u 0 * :r\r\nCAP REQ :sasl\r\n'
              % next(_n))
    raw_read(s, 0.8)
    s.sendall(f'AUTHENTICATE {mech}\r\n'.encode())
    return raw_read(s, 1)

def sasl_s(l):
    return ' SASL ' in l and ' S ' in l

@test
def sasl_mechlist_is_cap_value():
    w = client('mw', A, caps=['setname'])         # CAP LS 302 => cap-notify
    f = sasl_services('plain,EXTERNAL,plain')
    try:
        lw = w.read(1)
        assert find(lw, lambda l: ' NEW ' in l and 'sasl=PLAIN,EXTERNAL' in l), \
            f'no CAP NEW with the mechanisms: {lw}'
        assert ls_caps().get('sasl') == 'PLAIN,EXTERNAL', \
            f'sasl value on a.test: {ls_caps()}'

        # relayed to b.test over JELP
        s = raw(B)
        s.sendall(b'CAP LS 302\r\n')
        ls = raw_read(s, 1)
        assert find(ls, lambda l: ' LS ' in l and 'sasl=PLAIN,EXTERNAL' in l), \
            f'sasl value on b.test: {ls}'

        # a change is sent with CAP NEW
        f.send(':9ZZ ENCAP * MECHLIST :PLAIN')
        lw = w.read(1)
        assert find(lw, lambda l: ' NEW ' in l and l.endswith('sasl=PLAIN')), \
            f'no CAP NEW for the change: {lw}'
    finally:
        f.close()

@test
def sasl_unknown_mechanism_rejected():
    f = sasl_services()
    try:
        s = raw()
        ls = sasl_start(s, 'FOO')
        assert find(ls, lambda l: ' 908 ' in l and 'PLAIN,EXTERNAL' in l), \
            f'no RPL_SASLMECHS: {ls}'
        assert find(ls, lambda l: ' 904 ' in l), f'no ERR_SASLFAIL: {ls}'
        assert not find(f.read(0.5), sasl_s), 'FOO was sent to services'
        s.sendall(b'AUTHENTICATE PLAIN\r\n')
        l = f.wait(sasl_s)
        assert l and l.split()[-1] == 'PLAIN', \
            f'PLAIN not sent to services: {f.log[-5:]}'
    finally:
        f.close()

@test
def sasl_mechlist_forgotten_with_saslserv():
    sasl_services('PLAIN').close()
    time.sleep(0.5)
    f = sasl_services(None)                         # says nothing this time
    try:
        assert ls_caps().get('sasl') == '', \
            f'stale sasl value: {ls_caps()}'
        s = raw()
        ls = sasl_start(s, 'FOO')
        assert not find(ls, lambda l: ' 908 ' in l), f'FOO rejected: {ls}'
        l = f.wait(sasl_s)
        assert l and l.split()[-1] == 'FOO', \
            f'FOO not sent to services: {f.log[-5:]}'
    finally:
        f.close()

@test
def sasl_external_sends_certfp():
    if not A_SSL or not SSL_DIR:
        raise Skip('no TLS port (needs IO::Async::SSL and openssl)')
    cert, key = (os.path.join(SSL_DIR, n) for n in ('client.pem', 'client.key'))
    with open(cert) as fh:
        fp = hashlib.sha256(ssl.PEM_cert_to_DER_cert(fh.read())).hexdigest()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(cert, key)
    f = sasl_services()
    try:
        s = ctx.wrap_socket(socket.create_connection(('127.0.0.1', A_SSL)))
        s.settimeout(0.2)
        sasl_start(s, 'EXTERNAL')
        l = f.wait(sasl_s)
        assert l and l.split()[-2:] == ['EXTERNAL', fp], \
            f'no certfp with EXTERNAL: {l} (expected {fp})'
    finally:
        f.close()

# --- SU and SVSLOGIN only from services (#201) ---

def services6():
    f = Fake6(name='services6.test', sid='9SV')
    assert f.ready, f'TS6 link as services failed: {f.log}'
    return f

# the account c sees in a WHOIS for nick n, or None
def whois_account(c, n):
    pos = len(c.log)
    c.send(f'WHOIS {n}')
    c.wait(' 318 ')
    l = find(c.log[pos:], lambda l: cmd_of(l) == '330')
    return params_of(l[0])[2] if l else None

@test
def ts6_su_only_from_services():
    u = client('su', A, caps=[])
    w = client('sw', B, caps=[])
    f6 = Fake6()
    assert f6.ready, f'TS6 link failed: {f6.log}'
    sv = services6()
    try:
        uid = f6.uid(u.nick)
        assert sv.uid(u.nick) == uid

        # from an ordinary server: dropped, logged and not forwarded
        pos = log_size()
        f6.send(f':9ZZ ENCAP * SU {uid} mallory')
        time.sleep(1)
        assert whois_account(u, u.nick) is None, 'logged in by fake6.test'
        assert whois_account(w, u.nick) is None, 'logged in on b.test'
        assert not find(sv.read(0.5), lambda l: ' SU ' in l), \
            'SU from fake6.test forwarded'
        log = log_since(pos)
        assert 'ignoring SU' in log and 'fake6.test' in log, log[-500:]

        # from services: applied and forwarded
        sv.send(f':9SV ENCAP * SU {uid} alice')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'alice', 'not logged in by services'
        assert whois_account(w, u.nick) == 'alice', 'login not on b.test'
        assert f6.wait(lambda l: l.endswith(f' SU {uid} alice')), \
            f'login not forwarded to fake6.test: {f6.log[-5:]}'

        # an ordinary server can't log them out either
        f6.send(f':9ZZ ENCAP * SU {uid}')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'alice', 'logged out by fake6.test'

        sv.send(f':9SV ENCAP * SU {uid}')
        time.sleep(1)
        assert whois_account(u, u.nick) is None, 'not logged out by services'
        assert whois_account(w, u.nick) is None, 'logout not on b.test'
    finally:
        f6.close()
        sv.close()

@test
def ts6_svslogin_only_from_services():
    u = client('sl', A, caps=[])
    w = client('sm', B, caps=[])
    f6 = Fake6()
    assert f6.ready, f'TS6 link failed: {f6.log}'
    sv = services6()
    try:
        uid, wuid = f6.uid(u.nick), f6.uid(w.nick)

        # from an ordinary server: dropped and logged, whether for a.test
        # itself or to be forwarded to b.test
        pos = log_size()
        f6.send(f':9ZZ ENCAP a.test SVSLOGIN {uid} * * * mallory',
                f':9ZZ ENCAP b.test SVSLOGIN {wuid} * * * mallory')
        time.sleep(1)
        assert whois_account(u, u.nick) is None, 'logged in by fake6.test'
        assert whois_account(w, w.nick) is None, 'logged in on b.test'
        log = log_since(pos)
        assert log.count('ignoring SVSLOGIN') == 2 and 'fake6.test' in log, \
            log[-500:]

        # from services: applied here and forwarded to b.test
        sv.send(f':9SV ENCAP a.test SVSLOGIN {uid} * * * alice',
                f':9SV ENCAP b.test SVSLOGIN {wuid} * * * bob')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'alice', 'not logged in by services'
        assert whois_account(w, w.nick) == 'bob', 'not forwarded to b.test'
    finally:
        f6.close()
        sv.close()

@test
def ts6_login_from_ordinary_server():
    c = client('lo', A, caps=[])
    f6 = Fake6()
    assert f6.ready, f'TS6 link failed: {f6.log}'
    try:
        n, uid = nick('lr'), '9ZZAAAALO'
        f6.send(f':9ZZ EUID {n} 1 {int(time.time())} +i u fake.host 0 {uid} '
                'fake.host * :remote user',
                f':{uid} ENCAP * LOGIN carol')
        time.sleep(1)
        assert whois_account(c, n) == 'carol', 'LOGIN from fake6.test ignored'
    finally:
        f6.close()

# --- services behind another server, listed by name (#352) ---

# a.test's ircd.conf, beside its log
A_CONF = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(LOG))),
                      'etc', 'ircd.conf') if LOG else ''

def a_conf():
    with open(A_CONF) as f:
        return f.read()

# a.test's configuration text with servers = masks in [ services ]
def with_services_servers(text, masks):
    listed = ', '.join(f"'{m}'" for m in masks)
    new, n = re.subn(r'^\[ *services *\][^\n]*\n',
                     lambda m: f'{m.group(0)}    servers = [ {listed} ]\n',
                     text, count=1, flags=re.M)
    assert n == 1, 'no [ services ] block in a.test.conf'
    return new

# write a.test's configuration file and REHASH as an oper
def a_rehash(oper, text):
    with open(A_CONF, 'w') as f:
        f.write(text)
    oper.send('REHASH')
    oper.read(1.5)

@test
def ts6_services_listed_by_name():
    if not A_CONF:
        raise Skip('JUNO_TEST_LOG is not set')
    original = a_conf()
    op = client('ho', A, caps=[])
    op.send('OPER admin test')
    op.wait(' 381 ')
    u = client('hs', A, caps=[])
    w = client('hw', B, caps=[])
    f6 = Fake6()
    assert f6.ready, f'TS6 link failed: {f6.log}'
    try:
        # behind fake6.test (charybdis), so both take on its IRCd
        f6.send(':9ZZ SID hopsvc.test 2 9HS :services behind fake6',
                ':9ZZ SID other6.test 2 9OT :not services')
        uid, wuid = f6.uid(u.nick), f6.uid(w.nick)
        time.sleep(1)

        # not listed: ignored like any other server
        pos = log_size()
        f6.send(f':9HS ENCAP * SU {uid} mallory',
                f':9HS ENCAP b.test SVSLOGIN {wuid} * * * mallory')
        time.sleep(1)
        assert whois_account(u, u.nick) is None, 'logged in while unlisted'
        assert whois_account(w, w.nick) is None, 'logged in on b.test while unlisted'
        log = log_since(pos)
        assert 'ignoring SU' in log and 'ignoring SVSLOGIN' in log \
            and 'hopsvc.test' in log, log[-500:]

        # listed by a mask and REHASHed: accepted, and passed on to b.test
        a_rehash(op, with_services_servers(original, ['hop*.test']))
        f6.send(f':9HS ENCAP * SU {uid} alice',
                f':9HS ENCAP b.test SVSLOGIN {wuid} * * * bob')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'alice', 'SU from listed services'
        assert whois_account(w, u.nick) == 'alice', 'SU login not on b.test'
        assert whois_account(w, w.nick) == 'bob', 'SVSLOGIN not forwarded to b.test'
        f6.send(f':9HS ENCAP a.test SVSLOGIN {uid} * * * carol')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'carol', 'SVSLOGIN for a.test'

        # servers that aren't listed still can't
        pos = log_size()
        f6.send(f':9OT ENCAP * SU {uid} mallory',
                f':9ZZ ENCAP * SU {uid} mallory')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'carol', 'SU from an unlisted server'
        log = log_since(pos)
        assert log.count('ignoring SU') == 2 and 'other6.test' in log \
            and 'fake6.test' in log, log[-500:]

        # taken out of the list again: ignored after the REHASH
        a_rehash(op, original)
        pos = log_size()
        f6.send(f':9HS ENCAP * SU {uid}')
        time.sleep(1)
        assert whois_account(u, u.nick) == 'carol', 'logged out after unlisting'
        assert 'ignoring SU' in log_since(pos), 'not ignored after unlisting'
    finally:
        f6.close()
        a_rehash(op, original)

@test
def topics_are_bursted():
    a = client('tb', A, caps=[])
    ch = f'#tb{next(_n)}'
    join(ch, a)
    a.send(f'TOPIC {ch} :burst me')
    drain(a)
    f = Fake()
    try:
        f.read(2)
        assert find(f.log, lambda l: cmd_of(l) == 'TOPICBURST' and ch in l
                    and l.endswith(':burst me')), \
            f'no TOPICBURST: {[l for l in f.log if ch in l]}'
    finally:
        f.close()

# TOPIC #channel : clears the topic, here and on the other server
@test
def topic_can_be_cleared():
    a = client('tc', A, caps=[])
    b = client('tc', B, caps=[])
    ch = f'#tc{next(_n)}'
    join(ch, a, b)
    a.send(f'TOPIC {ch} :soon gone')
    for c in (a, b):
        c.wait(f' TOPIC {ch} :soon gone')
    a.send(f'TOPIC {ch} :')
    for c in (a, b):
        l = c.wait(f' TOPIC {ch} ')
        assert params_of(l)[-1] == '', f'{c.nick}: not cleared: {l}'
    for c in (a, b):
        c.send(f'TOPIC {ch}')
        l = c.wait(f' {ch} ')
        assert cmd_of(l) == '331', f'{c.nick}: topic still set: {l}'

# --- channel names ---

# the RPL_LIST lines a client gets
def list_lines(c):
    pos = len(c.log)
    c.send('LIST')
    c.wait(' 323 ')
    return [l for l in c.log[pos:] if cmd_of(l) == '322']

# true if a client sees a channel with exactly this name in LIST
def listed(c, name):
    line = re.compile(re.escape(f' 322 {c.nick} {name} ') + r'\d+ :')
    return any(line.search(l) for l in list_lines(c))

# a channel's modes, TS and members, as a member sees them
def chan_state(c, ch):
    pos = len(c.log)
    c.send(f'MODE {ch}')
    c.send(f'NAMES {ch}')
    c.wait(' 366 ')
    lines = c.log[pos:]
    num = lambda n: [params_of(l)[1:] for l in lines if cmd_of(l) == n]
    return (num('324'), num('329'),
            sorted(m for p in num('353') for m in p[-1].split()))

# a user on a.test joins the name of a channel on b.test followed by a
# separator and '1'. b.test read the SJOIN for that as the channel itself with
# TS 1, and reset it.
def takeover_attempt(sep):
    op = client('to', B, caps=[])
    mem = client('tm', A, caps=[])
    atk = client('ta', A, caps=[])
    ch = f'#to{next(_n)}'
    join(ch, op)
    op.send(f'MODE {ch} +ik sekrit')
    op.send(f'INVITE {mem.nick} {ch}')
    mem.wait(' INVITE ')
    mem.send(f'JOIN {ch} sekrit')
    mem.wait(' 366 ')
    op.wait(f':{mem.nick}!')
    before = chan_state(op, ch), chan_state(mem, ch)
    assert mem.nick in before[0][2], f'{mem.nick} not in {ch}: {before[0]}'
    name = f'{ch}{sep}1'
    atk.send(f'JOIN :{name}')
    la = drain(atk, op, mem, t=1.2)[0]
    after = chan_state(op, ch), chan_state(mem, ch)
    assert after[0] == before[0], \
        f'{ch} changed on b.test: {before[0]} -> {after[0]}'
    assert after[1] == before[1], \
        f'{ch} changed on a.test: {before[1]} -> {after[1]}'
    assert find(la, lambda l: cmd_of(l) == '403' and f' {name} :' in l), \
        f'no ERR_NOSUCHCHANNEL: {la}'
    assert not find(la, lambda l: cmd_of(l) == 'JOIN'), f'joined: {la}'
    for c in (atk, op):
        assert not listed(c, name), f'{name!r} exists for {c.nick}'

@test
def space_in_channel_name_cannot_take_over():
    takeover_attempt(' ')

@test
def tab_in_channel_name_cannot_take_over():
    # the message parser splits on any whitespace, not just spaces
    takeover_attempt('\t')

@test
def channel_names_with_bad_characters_rejected():
    # BEL and whitespace are refused, and a comma still separates names. NUL
    # and CR are dropped from lines, and LF ends them, so they can't get into
    # a name either. other control characters, like bold and colours, are
    # allowed, as in charybdis.
    a = client('bc', A, caps=[])
    b = client('bd', B, caps=[])
    n = next(_n)
    bad = [f'#bc{n}{c}x' for c in '\x07 \t\x0b\x0c']
    ok = f'#ok{n}\x02\x03\x1fx'
    for name in bad:
        a.send(f'JOIN :{name}')
    a.send(f'JOIN :#nul{n}\x00x')
    a.send(f'JOIN :#cr{n}\rx')
    a.send(f'JOIN #ca{n},#cb{n}')
    a.send(f'JOIN {ok}')
    la = drain(a)[0]
    for name in bad:
        assert find(la, lambda l: cmd_of(l) == '403' and f' {name} :' in l), \
            f'no ERR_NOSUCHCHANNEL for {name!r}: {la}'
    joins = [params_of(l)[0] for l in la if cmd_of(l) == 'JOIN']
    assert joins == [f'#nul{n}x', f'#cr{n}x', f'#ca{n}', f'#cb{n}', ok], \
        f'joined {joins}'
    for c in (a, b):
        lines = list_lines(c)
        made = find(lines, lambda l: f'#bc{n}' in l or '\x00' in l or '\r' in l)
        assert not made, f'created for {c.nick}: {made}'
        assert find(lines, lambda l: f' {ok} ' in l), \
            f'{ok!r} not listed for {c.nick}: {lines}'

@test
def refused_join_leaves_no_empty_channel():
    # a user in max_channel (100) channels who joins one that doesn't exist
    # gets ERR_TOOMANYCHANNELS. the channel was created anyway and left empty:
    # it showed in LIST, and the next user to join it didn't get the channel
    # automodes (+q and +o).
    full = client('jf', A, caps=[])
    other = client('jo', A, caps=[])
    n = next(_n)
    names = [f'#jf{n}x{i}' for i in range(100)]
    for i in range(0, 100, 20):
        full.send('JOIN ' + ','.join(names[i:i + 20]))
    full.wait(f' 366 {full.nick} {names[-1]} ', t=15)
    ch = f'#jf{n}new'
    full.send(f'JOIN {ch}')
    la = drain(full)[0]
    assert find(la, lambda l: cmd_of(l) == '405' and f' {ch} :' in l), \
        f'no ERR_TOOMANYCHANNELS: {la}'
    assert not listed(other, ch), f'{ch} exists after the refused join'
    other.send(f'JOIN {ch}')
    other.wait(' 366 ')
    members = chan_state(other, ch)[2]
    assert members == [f'~{other.nick}'], f'{ch} members: {members}'

@test
def invite_with_space_in_channel_name_rejected():
    # 'INVITE nick :#chan 1' reached b.test as an invitation to #chan, which
    # let the target into it although it was invite-only
    op = client('vo', B, caps=[])
    t = client('vt', B, caps=[])
    i = client('vi', A, caps=[])
    ch = f'#vi{next(_n)}'
    join(ch, op)
    op.send(f'MODE {ch} +i')
    op.wait(' MODE ')
    i.send(f'INVITE {t.nick} :{ch} 1')
    li, lt = drain(i, t)
    assert not find(lt, lambda l: cmd_of(l) == 'INVITE'), f'invited: {lt}'
    assert find(li, lambda l: cmd_of(l) == '403' and f' {ch} 1 :' in l), \
        f'no ERR_NOSUCHCHANNEL: {li}'
    t.send(f'JOIN {ch}')
    lt = drain(t)[0]
    assert not find(lt, lambda l: cmd_of(l) == 'JOIN'), \
        f'{t.nick} joined invite-only {ch}: {lt}'

@test
def kick_user_not_in_channel_441_order():
    # ERR_USERNOTINCHANNEL is <nick> <channel>, as it is for MODE +o
    op = client('ko', A, caps=[])
    t = client('kt', A, caps=[])
    ch = f'#ko{next(_n)}'
    join(ch, op)
    op.send(f'KICK {ch} {t.nick} :bye')
    l = find(drain(op)[0], lambda l: cmd_of(l) == '441')
    assert l and params_of(l[0])[:3] == [op.nick, t.nick, ch], \
        f'bad ERR_USERNOTINCHANNEL: {l}'

@test
def bad_channel_names_from_jelp_ignored():
    # names from servers get the same character check (but not the local
    # limits). a message with a bad one is ignored with a warning, and the
    # link stays up. FJOIN and INVITE for a user on b.test aren't passed on.
    a = client('jn', A, caps=[])
    b = client('jo', B, caps=[])
    n = next(_n)
    f = Fake()
    try:
        uid, buid = f.uid(a.nick), f.uid(b.nick)
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9ba {now} + {nick("jbad")} u fake.host fake.host '
               '127.0.0.9 :Fake',
               f':9 ENDBURST {now}')
        long_name = f'#jl{n}' + 'x' * 60    # over our length limit
        pos = log_size()
        f.send(f':9 SJOIN #js{n}\x07x {now} + :9ba',
               f':9 SJOIN #js{n},x {now} + :9ba',
               f':9ba JOIN #jj{n}\x07x {now}',
               f':9 FJOIN {uid} :#jf{n} 1',
               f':9 FJOIN {buid} #jf{n}\x07x',
               f':9ba INVITE {uid} :#ji{n} 1',
               f':9ba INVITE {buid} :#ji{n} 1',
               f':9 SJOIN {long_name} {now} +nt :9ba',
               f':9 SJOIN #jg{n} {now} +nt :9ba')   # a good one
        la, lb = drain(a, b)
        for c in (a, b):
            lines = list_lines(c)
            made = find(lines, lambda l: any(f'#j{k}{n}' in l for k in 'sjfi'))
            assert not made, f'created for {c.nick}: {made}'
            assert find(lines, lambda l: f' {long_name} ' in l), \
                f'{c.nick}: a name over our length limit was refused'
            assert find(lines, lambda l: f' #jg{n} ' in l), \
                f'{c.nick}: the good SJOIN after the bad ones was lost'
        for c, lc in ((a, la), (b, lb)):
            assert not find(lc, lambda l: cmd_of(l) in ('JOIN', 'INVITE')), \
                f'{c.nick} was joined or invited: {lc}'
        f.read(0.5)
        assert '<closed>' not in f.log, 'link dropped'
        log = log_since(pos)
        for cmd, want in (('SJOIN', 2), ('JOIN', 1), ('FJOIN', 2), ('INVITE', 2)):
            got = log.count(f'fake.test (9) sent {cmd} with invalid channel name')
            assert got == want, f'{got} warnings for {cmd}: {log[-1500:]}'
    finally:
        f.close()

@test
def bad_channel_names_from_ts6_ignored():
    # the same over TS6, where JOIN can have the name last
    a = client('tn', A, caps=[])
    b = client('tp', B, caps=[])
    n = next(_n)
    f = Fake6()
    try:
        assert f.ready, f'TS6 link failed: {f.log}'
        now = int(time.time())
        f.send(f':9ZZ EUID {nick("tbad")} 1 {now} +i u fake.host 127.0.0.9 '
               '9ZZBCN001 * * :Bad')
        pos = log_size()
        f.send(f':9ZZ SJOIN {now} #ts{n}\x07x + :@9ZZBCN001',
               f':9ZZ SJOIN {now} #ts{n},x + :9ZZBCN001',
               f':9ZZBCN001 JOIN {now} :#tj{n} 1',
               f':9ZZ SJOIN {now} #tg{n} +nt :9ZZBCN001')   # a good one
        drain(a)
        for c in (a, b):
            lines = list_lines(c)
            made = find(lines, lambda l: f'#ts{n}' in l or f'#tj{n}' in l)
            assert not made, f'created for {c.nick}: {made}'
            assert find(lines, lambda l: f' #tg{n} ' in l), \
                f'{c.nick}: the good SJOIN after the bad ones was lost'
        f.read(0.5)
        assert '<closed>' not in f.log, 'link dropped'
        log = log_since(pos)
        for cmd, want in (('SJOIN', 2), ('JOIN', 1)):
            got = len(re.findall(r'fake6\.test \(\d+\) sent '
                                 f'{cmd} with invalid channel name', log))
            assert got == want, f'{got} warnings for {cmd}: {log[-1500:]}'
    finally:
        f.close()

# --- user mode changes past the first link ---

# the UMODE messages fake.test got for a user
def umodes_of(f, uid):
    return find(f.log, lambda l: cmd_of(l) == 'UMODE'
                and l.startswith(f':{uid} '))

@test
def umode_relayed_past_first_link():
    # a b.test user's mode change reaches fake.test, behind a.test
    b = client('uj', B, caps=[])
    f = Fake()
    try:
        uid = f.uid(b.nick)
        b.send(f'MODE {b.nick} +w')
        l = f.wait(lambda l: cmd_of(l) == 'UMODE' and l.startswith(f':{uid} '))
        assert l and params_of(l) == ['+w'], f'UMODE relayed as {l!r}'
    finally:
        f.close()

@test
def oper_mode_relayed_to_ts6_past_first_link():
    # services linked to a.test see that a b.test user is an oper
    b = client('uo', B, caps=[])
    f = Fake6()
    try:
        assert f.ready, f'TS6 link failed: {f.log}'
        uid = f.uid(b.nick)
        b.send('OPER admin test')
        b.wait(' 381 ')
        l = f.wait(lambda l: cmd_of(l) == 'MODE' and l.startswith(f':{uid} '))
        assert l and params_of(l) == [uid, '+o'], f'MODE relayed as {l!r}'
    finally:
        f.close()

@test
def umode_from_fake_server_reaches_b():
    # a fake.test user's mode change reaches b.test, two links away
    b = client('ub', B, caps=[])
    f = Fake()
    try:
        uid = f.uid(b.nick)
        n = nick('fakebot')
        now = int(time.time())
        f.send(f':9 BURST {now}',
               ':9 AUM bot:B',
               f':9 UID 9ub {now} + {n} u fake.host fake.host 127.0.0.9 :Fake',
               f':9 ENDBURST {now}',
               ':9ub UMODE +B',
               f':9ub PRIVMSG {uid} :after the mode')
        b.wait('after the mode')        # b.test has handled the UMODE
        b.send(f'WHOIS {n}')
        w = b.read(1.5)
        assert find(w, lambda l: ' 335 ' in l), f'+B not relayed to b.test: {w}'
    finally:
        f.close()

@test
def forced_umode_acknowledged_past_first_link():
    # fake.test forces a mode on a b.test user, and the UMODE b.test
    # acknowledges it with comes back through a.test
    b = client('ug', B, caps=[])
    f = Fake()
    try:
        uid = f.uid(b.nick)
        f.send(f':9 FUMODE {uid} +w')
        b.wait(f'MODE {b.nick} :+w')
        l = f.wait(lambda l: cmd_of(l) == 'UMODE' and l.startswith(f':{uid} '))
        assert l and params_of(l) == ['+w'], f'FUMODE acknowledged as {l!r}'
    finally:
        f.close()

@test
def umode_relayed_to_ts6_in_its_servers_letters():
    # a.test translates a fake.test user's modes for fake6.test from
    # fake.test's letters, not its own: o is deaf there, not IRC operator
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        f = Fake()
        try:
            n = nick('umdeaf')
            now = int(time.time())
            f.send(f':9 BURST {now}',
                   ':9 AUM deaf:o',
                   f':9 UID 9ud {now} + {n} u fake.host fake.host 127.0.0.9 :Modes',
                   f':9 ENDBURST {now}')
            uid = f6.uid(n)
            f.send(':9ud UMODE +o')
            l = f6.wait(lambda l: cmd_of(l) == 'MODE' and l.startswith(f':{uid} '))
            assert l and params_of(l) == [uid, '+D'], f'MODE relayed as {l!r}'
        finally:
            f.close()
    finally:
        f6.close()

@test
def noop_umode_not_relayed():
    # fake.test gets the +w that follows a +i which changes nothing, and no
    # UMODE before it. b.test drops the +i itself, so this checks the end
    # result; noop_umode_from_fake_server_not_relayed checks a.test's guard
    b = client('un', B, caps=[])        # automodes +ix
    f = Fake()
    try:
        uid = f.uid(b.nick)
        b.send(f'MODE {b.nick} +i')
        b.send(f'MODE {b.nick} +w')
        f.wait(lambda l: l == f':{uid} UMODE +w')
        um = umodes_of(f, uid)
        assert um == [f':{uid} UMODE +w'], f'UMODEs for {b.nick}: {um}'
    finally:
        f.close()

@test
def noop_forced_umode_not_relayed():
    # an FUMODE which changes nothing isn't answered with an empty UMODE
    a = client('uf', A, caps=[])        # automodes +ix
    f = Fake()
    try:
        uid = f.uid(a.nick)
        f.send(f':9 FUMODE {uid} +i', f':9 FUMODE {uid} +w')
        f.wait(lambda l: l == f':{uid} UMODE +w')
        um = umodes_of(f, uid)
        assert um == [f':{uid} UMODE +w'], f'UMODEs for {a.nick}: {um}'
    finally:
        f.close()

@test
def noop_ts6_umode_not_relayed():
    # for a TS6 user, a.test relays what changed, not the mode string it got
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        n = nick('umts')
        now = int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZUMO001 * * :Modes')
        f = Fake()
        try:
            uid = f.uid(n)
            f6.send(':9ZZUMO001 MODE 9ZZUMO001 +i',
                    ':9ZZUMO001 MODE 9ZZUMO001 +w')
            f.wait(lambda l: l == f':{uid} UMODE +w')
            um = umodes_of(f, uid)
            assert um == [f':{uid} UMODE +w'], f'UMODEs for {n}: {um}'
        finally:
            f.close()
    finally:
        f6.close()

@test
def noop_umode_from_fake_server_not_relayed():
    # a UMODE from fake.test which changes nothing doesn't reach fake6.test
    # as MODE uid +
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        f = Fake()
        try:
            n = nick('umjelp')
            now = int(time.time())
            f.send(f':9 BURST {now}',
                   ':9 AUM invisible:i wallops:w',
                   f':9 UID 9un {now} +i {n} u fake.host fake.host 127.0.0.9 :Modes',
                   f':9 ENDBURST {now}')
            uid = f6.uid(n)
            f.send(':9un UMODE +i', ':9un UMODE +w')
            f6.wait(lambda l: l == f':{uid} MODE {uid} +w')
            m = find(f6.log, lambda l: cmd_of(l) == 'MODE'
                     and l.startswith(f':{uid} '))
            assert m == [f':{uid} MODE {uid} +w'], f'MODEs for {n}: {m}'
        finally:
            f.close()
    finally:
        f6.close()

# --- oper flags: GRANT, UNGRANT and FOPER ---

# the first line c reads within t seconds that pred accepts, or None
def wait_for(c, pred, t=5):
    end = time.time() + t
    while time.time() < end:
        for l in c.read(0.3):
            if pred(l):
                return l
    return None

# a client opered with the admin block, which has all flags
def oper(base, port=A):
    c = client(base, port, caps=[])
    c.send('OPER admin test')
    c.wait('You are now subscribed to')
    return c

# whether c sees n as an IRC operator in WHOIS
def whois_oper(c, n):
    mark = len(c.log)
    c.send(f'WHOIS {n}')
    c.wait(' 318 ')
    return bool(find(c.log[mark:], lambda l: cmd_of(l) == '313'
                     and params_of(l)[1] == n))

# whether c may use BANS, which needs the list_bans flag
def can_list_bans(c):
    c.send('BANS')
    l = wait_for(c, lambda l: ' 481 ' in l or 'Bans:' in l)
    assert l, f'{c.nick}: no reply to BANS'
    return ' 481 ' not in l

# a line telling c that its user modes changed by mode, e.g. '+o'
def umode(c, mode):
    return lambda l: cmd_of(l) == 'MODE' and params_of(l) == [c.nick, mode]

@test
def grant_gives_flags_to_target():
    op = oper('go')
    t = client('gt', A, caps=[])
    w = client('gw', A, caps=[])
    assert not can_list_bans(t), 'BANS allowed before GRANT'
    mo, mt = len(op.log), len(t.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(t, lambda l: 'You now have flags' in l)
    assert l and l.endswith(':You now have flags: list_bans'), \
        f'target not given the flags: {t.log[mt:]}'
    assert find(t.log[mt:], umode(t, '+o')) and \
        find(t.log[mt:], lambda l: ' 381 ' in l), \
        f'target not made an IRC operator: {t.log[mt:]}'
    assert whois_oper(w, t.nick), 'target not an IRC operator in WHOIS'
    assert can_list_bans(t), 'target can not use BANS after GRANT'
    assert wait_for(op, lambda l: f'granted flags to {t.nick} ' in l), \
        f'no grant notice: {op.log[mo:]}'
    assert can_list_bans(op) and \
        not find(op.log[mo:], lambda l: 'You now have flags' in l), \
        f"the oper's own flags changed: {op.log[mo:]}"

    # nothing to add, so nothing is announced
    mo = len(op.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(op, lambda l: 'Grant:' in l)
    assert l and 'already has' in l, f'GRANT of a flag it has: {op.log[mo:]}'

    # other servers read a '-' prefix as a removal, so GRANT refuses it
    mo, mt = len(op.log), len(t.log)
    op.send(f'GRANT {t.nick} -list_bans')
    l = wait_for(op, lambda l: 'Grant:' in l)
    assert l and 'UNGRANT' in l, f'GRANT of a -flag: {op.log[mo:]}'
    assert can_list_bans(t) and \
        not find(t.log[mt:], lambda l: 'You now have flags' in l), \
        f'target changed by GRANT of a -flag: {t.log[mt:]}'

@test
def ungrant_takes_flags_from_target():
    op = oper('uo')
    t = oper('ut')
    w = client('uw', A, caps=[])
    mo, mt = len(op.log), len(t.log)
    op.send(f'UNGRANT {t.nick} *')
    assert wait_for(t, umode(t, '-o')), f'target not deopered: {t.log[mt:]}'
    assert not whois_oper(w, t.nick), 'target still an IRC operator in WHOIS'
    assert not can_list_bans(t), 'target can still use BANS'
    assert not find(t.log[mt:], lambda l: 'subscribed to' in l), \
        f'deopered target told about its server notices: {t.log[mt:]}'
    assert whois_oper(w, op.nick) and can_list_bans(op), \
        'the oper lost its own flags'
    assert not find(op.log[mo:], lambda l: cmd_of(l) == 'MODE'), \
        f"the oper's own modes changed: {op.log[mo:]}"

    # nothing to remove from a user who never had flags, so nothing is
    # announced
    mo = len(op.log)
    op.send(f'UNGRANT {w.nick} kill')
    l = wait_for(op, lambda l: 'Grant:' in l or 'Ungrant:' in l)
    assert l and "doesn't have" in l, \
        f'UNGRANT of a flag it lacks: {op.log[mo:]}'

    # a later GRANT gives the flags alone, not the server notices it had
    mt = len(t.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(t, lambda l: 'You now have flags' in l)
    assert l and l.endswith(':You now have flags: list_bans'), \
        f'target not given the flags again: {t.log[mt:]}'
    assert can_list_bans(t) and \
        not find(t.log[mt:], lambda l: 'subscribed to' in l), \
        f'server notices back after GRANT: {t.log[mt:]}'

@test
def grant_and_ungrant_remote_user():
    op = oper('ro')
    t = client('rt', B, caps=[])
    wa = client('rwa', A, caps=[])
    wb = client('rwb', B, caps=[])
    mo, mt = len(op.log), len(t.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(t, lambda l: 'You now have flags' in l)
    assert l and l.endswith(':You now have flags: list_bans'), \
        f'target not given the flags: {t.log[mt:]}'
    assert find(t.log[mt:], lambda l: ' 381 ' in l), \
        f'no RPL_YOUREOPER: {t.log[mt:]}'
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'gained flags on b.test: list_bans' in l), \
        f'a.test not told about the flags: {op.log[mo:]}'
    for w in (wa, wb):
        assert whois_oper(w, t.nick), \
            f'{w.nick}: target not an IRC operator after GRANT'
    assert can_list_bans(t), 'target can not use BANS after GRANT'

    mo, mt = len(op.log), len(t.log)
    op.send(f'UNGRANT {t.nick} list_bans')
    assert wait_for(t, umode(t, '-o')), f'target not deopered: {t.log[mt:]}'
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'is no longer an IRC operator' in l), \
        f'a.test not told about the removal: {op.log[mo:]}'
    for w in (wa, wb):
        assert not whois_oper(w, t.nick), \
            f'{w.nick}: target still an IRC operator after UNGRANT'
    assert not can_list_bans(t), 'target can still use BANS after UNGRANT'

@test
def ungrant_all_from_remote_oper():
    # UNGRANT * from a.test takes every flag from an oper on b.test
    op = oper('xo')
    t = oper('xt', B)
    w = client('xw', A, caps=[])
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'gained flags on b.test' in l), \
        f'a.test not told about the oper: {op.log}'
    mo, mt = len(op.log), len(t.log)
    op.send(f'UNGRANT {t.nick} *')
    assert wait_for(t, umode(t, '-o')), f'target not deopered: {t.log[mt:]}'
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'is no longer an IRC operator' in l), \
        f'a.test not told about the removal: {op.log[mo:]}'
    assert not whois_oper(w, t.nick), 'target still an IRC operator on a.test'
    assert not can_list_bans(t), 'target can still use BANS'
    assert whois_oper(w, op.nick) and can_list_bans(op), \
        'the oper lost its own flags'

    # a.test knows there is nothing left to remove
    mo = len(op.log)
    op.send(f'UNGRANT {t.nick} *')
    l = wait_for(op, lambda l: 'Grant:' in l or 'Ungrant:' in l)
    assert l and "doesn't have" in l, f'second UNGRANT *: {op.log[mo:]}'

@test
def grant_relayed_through_a():
    # GRANT and UNGRANT on b.test reach servers linked to a.test: the user
    # mode as well as the flags
    ob = oper('bo', B)
    t = client('bt', B, caps=[])
    f = Fake()
    try:
        assert f.ready, f'link failed: {f.log}'
        uid = f.uid(t.nick)
        mine = lambda l: strip_tags(l).startswith(f':{uid} ')
        for cmd, mode, flag in (('GRANT', '+o', 'list_bans'),
                                ('UNGRANT', '-o', '-list_bans')):
            mark = len(f.log)
            ob.send(f'{cmd} {t.nick} list_bans')
            f.wait(lambda l: mine(l) and cmd_of(l) == 'OPER')
            got = [strip_tags(l) for l in f.log[mark:] if mine(l)]
            assert got == [f':{uid} UMODE {mode}', f':{uid} OPER {flag}'], \
                f'{cmd} relayed as {got}'
    finally:
        f.close()

@test
def foper_removal_relayed():
    # a flag removed with FOPER is removed on the user's server, and the
    # OPER it answers with is relayed to other servers as a removal
    t = oper('ft', B)
    f = Fake()
    try:
        assert f.ready, f'link failed: {f.log}'
        uid = f.uid(t.nick)
        f.send(f':9 FOPER {uid} -list_bans')
        l = wait_for(t, lambda l: 'You now have flags' in l)
        assert l and 'list_bans' not in l.split('flags: ', 1)[1].split(), \
            f'flag not removed on b.test: {l}'
        l = f.wait(lambda l: cmd_of(l) == 'OPER'
                   and params_of(l) in (['list_bans'], ['-list_bans']))
        assert l and strip_tags(l) == f':{uid} OPER -list_bans', \
            f'removal relayed as {l!r}'
    finally:
        f.close()

@test
def foper_without_change_is_quiet():
    # a FOPER that changes nothing tells no one
    t = oper('fq', B)
    f = Fake()
    try:
        assert f.ready, f'link failed: {f.log}'
        uid = f.uid(t.nick)
        mt, mf = len(t.log), len(f.log)
        # it has list_bans already. the -kill after it is a change to wait for
        f.send(f':9 FOPER {uid} list_bans', f':9 FOPER {uid} -kill')
        l = wait_for(t, lambda l: 'You now have flags' in l
                     and 'kill' not in l.split('flags: ', 1)[1].split())
        assert l, f'flag not removed on b.test: {t.log[mt:]}'
        got = find(t.log[mt:], lambda l: 'You now have flags' in l)
        assert len(got) == 1, f'told about a FOPER that changed nothing: {got}'
        l = f.wait(lambda l: cmd_of(l) == 'OPER'
                   and params_of(l) in (['list_bans'], ['-kill']))
        assert l and strip_tags(l) == f':{uid} OPER -kill', \
            f'OPER relayed: {f.log[mf:]}'
    finally:
        f.close()

@test
def grant_refused_for_ts6_user():
    # TS6 can't carry flags, so GRANT says so instead of announcing a grant
    # that never happens
    op = oper('so')
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        n = nick('grantts')
        now = int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZGRT001 '
                '* * :Grant', ':9ZZ PING fake6.test')
        assert f6.wait(lambda l: cmd_of(l) == 'PONG'), f'no PONG: {f6.log}'
        mo = len(op.log)
        op.send(f'GRANT {n} list_bans')
        l = wait_for(op, lambda l: 'Grant:' in l)
        assert l and "Can't" in l and 'fake6.test' in l, \
            f'GRANT for a TS6 user: {op.log[mo:]}'
    finally:
        f6.close()

@test
def modules_needs_oper_flag():
    # the list of loaded modules and their versions is for opers only
    c = client('mu', A, caps=[])
    c.send('MODULES Modules')
    l = wait_for(c, lambda l: ' 481 ' in l or 'Loaded IRCd modules' in l)
    assert l and ' 481 ' in l, f'MODULES allowed without the flag: {c.log}'
    op = oper('mo')
    mo = len(op.log)
    op.send('MODULES Modules')
    assert wait_for(op, lambda l: 'End of modules list' in l), \
        f'MODULES refused to an oper: {op.log[mo:]}'
    assert find(op.log[mo:], lambda l: '\x02Modules\x02' in l), \
        f'MODULES Modules not listed: {op.log[mo:]}'

# --- channel modes ---

COLORED = '\x0304,01red\x03 \x02bold\x02 \x0fplain'     # +c leaves 'red bold plain'

def msgid_time(line):
    t = tags_of(line)
    return t.get('msgid'), t.get('time')

@test
def nocolor_strips_for_remote_members():
    # the sender's server strips the colors (+c), and other servers deliver
    # the text as it was stripped. every copy has the same msgid and time.
    a = client('na', A, caps=ALL)
    m = client('nm', A, caps=[])
    b = client('nb', B, caps=ALL)
    ch = f'#nc{next(_n)}'
    join(ch, a)
    join(ch, m, b)
    a.send(f'MODE {ch} +c')
    b.wait(f'MODE {ch} +c')
    for cmd, frm, to in (('PRIVMSG', a, b), ('PRIVMSG', b, a),
                         ('NOTICE', a, b)):
        frm.send(f'{cmd} {ch} :{COLORED}')
        got = {c: c.wait(f' {cmd} {ch} :') for c in (a, m, b)}
        for c, l in got.items():
            assert params_of(l)[1] == 'red bold plain', \
                f'{cmd} from {frm.nick}: {c.nick} got {l!r}'
        echo, copy = got[frm], got[to]
        assert msgid_time(echo)[0] and msgid_time(echo) == msgid_time(copy), \
            (echo, copy)

@test
def nocolor_strips_for_ts6_servers():
    # TS6 servers get the stripped text too
    a = client('nt', A, caps=[])
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        ch = f'#nt{next(_n)}'
        join(ch, a)
        a.send(f'MODE {ch} +c')
        l = f6.wait(lambda l: cmd_of(l) == 'TMODE' and params_of(l)[1:] == [ch, '+c'])
        assert l, f'no TMODE +c: {f6.log[-5:]}'

        # a member on fake6.test. it joins with the channel's TS, so a.test
        # keeps its modes.
        n, now = nick('ncts'), int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZNOC001 * * :Fake',
                f':9ZZ SJOIN {params_of(l)[0]} {ch} + :9ZZNOC001')
        a.wait(f'{n}!u@fake.host JOIN {ch}')
        a.send(f'PRIVMSG {ch} :{COLORED}')
        l = f6.wait(lambda l: cmd_of(l) == 'PRIVMSG' and params_of(l)[0] == ch)
        assert l and params_of(l)[1] == 'red bold plain', f'fake6.test got {l!r}'
    finally:
        f6.close()

@test
def opmoderated_relayed_to_remote_ops():
    # a message blocked by +m in a +z channel reaches the ops on other servers,
    # with the msgid and time of the sender's copy, and no one else
    o = client('zo', B, caps=ALL)
    u = client('zu', A, caps=ALL)
    r = client('zr', B, caps=[])
    ch = f'#z{next(_n)}'
    join(ch, o)
    join(ch, u, r)
    o.send(f'MODE {ch} +mz')
    u.wait(f'MODE {ch} +mz')
    u.send(f'PRIVMSG {ch} :held')
    echo, copy = u.wait(f' PRIVMSG {ch} :held'), o.wait(f' PRIVMSG {ch} :held')
    assert msgid_time(echo)[0] and msgid_time(echo) == msgid_time(copy), \
        (echo, copy)
    lr = r.read(0.5)
    assert not find(lr, lambda l: 'held' in l), f'sent to a non-op: {lr}'

# --- WHOX ---

# the RPL_WHOSPCRPL (354) params after the requesting nick, keyed by the
# param at nick_at
def whox(c, query, nick_at):
    start = len(c.log)
    c.send(f'WHO {query}')
    c.wait(' 315 ')
    return {p[nick_at]: p for p in
            (params_of(l)[1:] for l in c.log[start:] if cmd_of(l) == '354')}

@test
def whox_account_idle_and_op_level():
    # %tnuhaflor gives: type, user, host, nick, flags, idle, account, op level,
    # realname. a logged-out user's account is 0, not *, and op level is n/a.
    q = client('wq', A)
    i = client('wi', A)
    o = client('wo', A)
    ch = f'#wx{next(_n)}'
    join(ch, q, i, o)
    f = Fake()
    try:
        f.send(f':9 SASLSET a.test {f.uid(i.nick)} * * * wxacct')
        drain(i)
        rows = whox(q, f'{ch} %tnuhaflor,42', 3)
        assert set(rows) == {q.nick, i.nick, o.nick}, rows
        for n, p in rows.items():
            assert p[0] == '42' and p[7] == 'n/a' and p[8] == 'Real Name', p
            assert 0 <= int(p[5]) < 600, f'{n}: idle {p[5]}'
        assert rows[i.nick][6] == 'wxacct', rows[i.nick]
        assert rows[o.nick][6] == '0', f'logged-out account: {rows[o.nick]}'
    finally:
        f.close()

@test
def whox_remote_user_idle_is_zero():
    # a.test can't see how long a b.test user has been idle
    q = client('wr', A)
    b = client('wb', B)
    join(f'#wr{next(_n)}', q, b)       # they're +i
    rows = whox(q, f'{b.nick} %tnla,7', 1)
    assert b.nick in rows, rows
    assert rows[b.nick] == ['7', b.nick, '0', '0'], rows[b.nick]

# test/run.sh blocks +example/blocked and +example/blocked2 with a list that
# has duplicates, a '+' prefix and an exemption which means nothing without *
@test
def clienttagdeny_isupport_deduped():
    c = client('cd', caps=[])
    c.send('VERSION')
    vals = [t.split('=', 1)[1]
            for l in find(c.read(1), lambda l: ' 005 ' in l)
            for t in strip_tags(l).split(' :')[0].split()[3:]
            if t.startswith('CLIENTTAGDENY=')]
    assert vals == ['example/blocked,example/blocked2'], vals

@test
def clienttagdeny_privmsg_tags_stripped():
    a = client('cpa', A, caps=ALL)
    e = client('cpe', A, caps=ALL)
    c = client('cpc', B, caps=ALL)
    ch = f'#ctd{next(_n)}'
    join(ch, a, e, c)
    a.send(f'@+example/blocked=1;+example/blocked2;+ok=1 PRIVMSG {ch} :hi')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        p = find(ls, lambda l: cmd_of(l) == 'PRIVMSG')
        assert p, f'{who} did not get the message: {ls}'
        t = tags_of(p[0])
        assert '+example/blocked' not in t and '+example/blocked2' not in t, \
            f'{who}: blocked tag relayed: {p[0]}'
        assert t.get('+ok') == '1', f'{who}: allowed tag lost: {p[0]}'

@test
def clienttagdeny_tagmsg_with_only_blocked_tags_dropped():
    a = client('cta', A, caps=ALL)
    e = client('cte', A, caps=ALL)
    c = client('ctc', B, caps=ALL)
    ch = f'#ctt{next(_n)}'
    join(ch, a, e, c)
    a.send(f'@+example/blocked=1 TAGMSG {ch}')
    a.send(f'@+example/blocked2 TAGMSG {c.nick}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        assert not find(ls, lambda l: cmd_of(l) == 'TAGMSG'), \
            f'{who}: TAGMSG with only blocked tags sent: {ls}'
    a.send(f'@+example/blocked=1;+typing=active TAGMSG {ch}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        p = find(ls, lambda l: cmd_of(l) == 'TAGMSG')
        assert p, f'{who} did not get the TAGMSG: {ls}'
        t = tags_of(p[0])
        assert t.get('+typing') == 'active' and '+example/blocked' not in t, \
            f'{who}: {p[0]}'

@test
def clienttagdeny_from_server_stripped():
    a = client('cs', A, caps=ALL)
    n = next(_n)
    f = Fake()
    try:
        uid = f.uid(a.nick)
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9aa {now} + ctdfake{n} u fake.host fake.host 127.0.0.9 :Fake',
               f':9 ENDBURST {now}',
               f'@+example/blocked=x;+ok=1 :9aa PRIVMSG {uid} :from a server')
        p = find(drain(a)[0], lambda l: cmd_of(l) == 'PRIVMSG')
        assert p, 'message from the fake server not delivered'
        t = tags_of(p[0])
        assert '+example/blocked' not in t, f'blocked tag relayed: {p[0]}'
        assert t.get('+ok') == '1', f'allowed tag lost: {p[0]}'
    finally:
        f.close()

# --- account-extban ---

@test
def account_extban_isupport():
    c = client('ae', caps=[])
    c.send('VERSION')
    toks = {}
    for l in find(c.read(1), lambda l: ' 005 ' in l):
        for t in strip_tags(l).split(' :')[0].split()[3:]:
            k, _, v = t.partition('=')
            toks[k] = v
    assert toks.get('EXTBAN') == '$,or', f'EXTBAN: {toks.get("EXTBAN")}'
    assert toks.get('ACCOUNTEXTBAN') == 'r', \
        f'ACCOUNTEXTBAN: {toks.get("ACCOUNTEXTBAN")}'

# whether c can join ch. a user who can is parted again.
def can_join(c, ch):
    c.send(f'JOIN {ch}')
    end = time.time() + 5
    while time.time() < end:
        for l in c.read(0.3):
            if cmd_of(l) == 'JOIN' and l.startswith(f':{c.nick}!'):
                c.send(f'PART {ch}')
                c.wait(' PART ')
                return True
            if cmd_of(l) == '474':
                return False
    raise Exception(f'{c.nick}: no JOIN or 474 for {ch}; '
                    f'log tail: {c.log[-10:]}')

# --- channel key (+k) ---

@test
def channel_key_refuses_wrong_key():
    op = client('ko', A)
    u = client('ku', A)
    ch = f'#key{next(_n)}'
    join(ch, op)
    op.send(f'MODE {ch} +k sesame')
    op.wait(f'MODE {ch} +k ')
    for key in ('', ' wrong'):
        u.send(f'JOIN {ch}{key}')
        l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '475', '481'))
        assert l and cmd_of(l) == '475', \
            f'JOIN {ch}{key}: want ERR_BADCHANNELKEY (475), got {l}'
    u.send(f'JOIN {ch} sesame')
    l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '475'))
    assert l and cmd_of(l) == 'JOIN', f'right key refused: {l}'

@test
def channel_keys_match_channels_in_order():
    # JOIN #a,#b,#c keyA,keyB: each key goes with the channel in the same
    # position, and a channel past the end of the key list gets no key.
    op = client('kmo', A)
    u = client('kmu', A)
    a, b, c = (f'#keys{next(_n)}' for _ in range(3))
    join(a, op)
    join(b, op)
    join(c, op)
    op.send(f'MODE {a} +k alpha')
    op.wait(f'MODE {a} +k ')
    op.send(f'MODE {b} +k beta')
    op.wait(f'MODE {b} +k ')
    u.send(f'JOIN {a},{b},{c} alpha,beta')
    got = {}
    end = time.time() + 5
    while len(got) < 3 and time.time() < end:
        for l in u.read(0.3):
            if cmd_of(l) in ('JOIN', '475'):
                p = params_of(l)
                got[p[0] if cmd_of(l) == 'JOIN' else p[1]] = cmd_of(l)
    assert got == {a: 'JOIN', b: 'JOIN', c: 'JOIN'}, \
        f'want all three joined, got {got}'

# --- invite only (+i) ---

@test
def invite_only_refuses_uninvited():
    op = client('io', A, caps=[])
    u = client('iu', A, caps=[])
    ch = '#io' + str(next(_n))
    join(ch, op)
    op.send(f'MODE {ch} +i')
    op.wait(f'MODE {ch} +i')
    u.send(f'JOIN {ch}')
    l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '472', '473'))
    assert l and cmd_of(l) == '473', \
        f'want ERR_INVITEONLYCHAN (473), got {l}'
    op.send(f'INVITE {u.nick} {ch}')
    u.wait(' INVITE ')
    u.send(f'JOIN {ch}')
    l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '473'))
    assert l and cmd_of(l) == 'JOIN', f'invited user refused: {l}'

# --- wildcard masks ---

@test
def mask_wildcards_match_quickly():
    # a mask with many wildcards used to be matched by a backtracking regex,
    # which froze the server for minutes on a subject like this one.
    op = client('mw', A)
    watcher = client('mx', A)
    ch = f'#mw{next(_n)}'
    join(ch, op)
    mask = '*a' * 9 + '*b*!*@*'
    op.send(f'MODE {ch} +b {mask}')
    op.wait(f'MODE {ch} +b ')
    name = 'b' + 'a' * 28
    victim = C(name, A, user=name)
    started = time.time()
    assert can_join(victim, ch), 'the mask does not match this user'
    assert alive(watcher), 'the server stopped answering while matching'
    took = time.time() - started
    assert took < 4, f'matching took {took:.1f}s'

@test
def mask_wildcards_semantics():
    op = client('ms', A)
    ch = f'#ms{next(_n)}'
    join(ch, op)
    joe = C('wild-joe', A, user='joe')
    for mask, banned in (
        ('wild-joe!*@*',        True),      # literal
        ('WILD-JOE!*@*',        True),      # case-insensitive
        ('wild-j?e!*@*',        True),      # ? is exactly one character
        ('wild-jo?e!*@*',       False),
        ('w*d-*e!*j*e@*',       True),      # several *
        ('*!*joe@*',            True),      # * may match nothing
        ('**wild***joe**!*@*',  True),      # runs of * are one *
        ('wild-joe',            False),     # the whole mask must match
        ('*!*@*.nowhere',       False),
    ):
        op.send(f'MODE {ch} +b {mask}')
        op.wait(f'MODE {ch} +b ')
        got = not can_join(joe, ch)
        op.send(f'MODE {ch} -b {mask}')
        op.wait(f'MODE {ch} -b ')
        assert got == banned, f'{mask}: banned={got}, expected {banned}'

@test
def mask_matches_casemapped_characters():
    # under rfc1459 casemapping [ ] \ ~ are the uppercase of { } | ^, in the
    # mask and in what it is matched against alike.
    op = client('mb', A)
    ch = f'#mb{next(_n)}'
    join(ch, op)
    joe = C('[away]jo^e', A, user='joe')
    for mask in ('[away]jo^e!*@*', '{AWAY}jo~e!*@*', '[a*]*!*@*'):
        op.send(f'MODE {ch} +b {mask}')
        op.wait(f'MODE {ch} +b ')
        assert not can_join(joe, ch), f'{mask} did not ban {joe.nick}'
        op.send(f'MODE {ch} -b {mask}')
        op.wait(f'MODE {ch} -b ')

@test
def account_extban_matches_accounts():
    op = client('ao', A)
    bad = client('ab', A)
    good = client('ag', A)
    anon = client('an', A)
    f = Fake()
    try:
        f.send(f':9 SASLSET a.test {f.uid(bad.nick)} * * * Bad[Acct]',
               f':9 SASLSET a.test {f.uid(good.nick)} * * * goodacct')
        drain(bad, good)

        # $r:account follows rfc1459 casemapping and takes wildcards
        for mask in ('$r:bad{acct}', '$r:BAD*'):
            ch = f'#ae{next(_n)}'
            join(ch, op)
            op.send(f'MODE {ch} +b {mask}')
            op.wait(f'MODE {ch} +b {mask}')
            assert not can_join(bad, ch), f'{mask} did not ban Bad[Acct]'
            assert can_join(good, ch), f'{mask} banned goodacct'
            assert can_join(anon, ch), f'{mask} banned a logged-out user'

        # $r alone matches anyone logged in
        ch = f'#ae{next(_n)}'
        join(ch, op)
        op.send(f'MODE {ch} +b $r')
        op.wait(f'MODE {ch} +b $r')
        assert not can_join(good, ch), '$r did not ban goodacct'
        assert can_join(anon, ch), '$r banned a logged-out user'
    finally:
        f.close()

# --- no-implicit-names ---

@test
def no_implicit_names_on_join():
    assert 'no-implicit-names' in CAPS, f'not advertised; LS={sorted(CAPS)}'
    p = client('np', A, caps=[])
    q = client('nq', A, caps=['no-implicit-names'])
    assert q.acked == ['no-implicit-names'], f'not ACKed: {q.acked}'
    ch = f'#nin{next(_n)}'

    # without the cap, JOIN still gets 353/366
    p.send(f'JOIN {ch}')
    p.wait(' 366 ')
    assert find(p.log, lambda l: cmd_of(l) == '353' and ch in l), \
        'no 353 without the cap'
    p.send(f'TOPIC {ch} :nin topic')
    drain(p)

    # with it, JOIN and the topic, but no 353/366
    pos = len(q.log)
    q.send(f'JOIN {ch}')
    q.wait(' 332 ')
    q.read(1.5)
    got = q.log[pos:]
    assert find(got, lambda l: cmd_of(l) == 'JOIN' and ch in l), \
        f'no JOIN: {got}'
    assert not find(got, lambda l: cmd_of(l) in ('353', '366')), \
        f'implicit NAMES sent: {got}'

    # an explicit NAMES still works
    pos = len(q.log)
    q.send(f'NAMES {ch}')
    q.wait(' 366 ')
    names = ' '.join(params_of(l)[-1] for l in q.log[pos:]
                     if cmd_of(l) == '353')
    listed = {n.lstrip('~&@%+') for n in names.split()}
    assert {p.nick, q.nick} <= listed, f'NAMES listed {names!r}'

# --- extended-monitor ---

EM_CAPS = ['extended-monitor', 'away-notify', 'account-notify', 'chghost',
           'setname']

# lines from nick with one of the given commands
def from_nick(lines, nick, *cmds):
    return find(lines, lambda l: cmd_of(l) in cmds and
                strip_tags(l).startswith(f':{nick}!'))

@test
def extended_monitor_notifications():
    assert 'extended-monitor' in CAPS, f'extended-monitor not offered: {CAPS}'
    t = client('et', A, caps=['setname'])
    r = client('er', B, caps=[])
    w = client('ew', A, caps=EM_CAPS)                       # gets everything
    p = client('ep', A, caps=EM_CAPS[1:])                   # no extended-monitor
    n = client('en', A, caps=['extended-monitor'])          # no notify caps
    for c in (w, p, n):
        c.send(f'MONITOR + {t.nick},{r.nick}')
    drain(w, p, n)
    cmds = ('AWAY', 'ACCOUNT', 'CHGHOST', 'SETNAME', 'QUIT', 'JOIN')

    t.send('AWAY :gone')
    lw, lp, ln = drain(w, p, n)
    away = from_nick(lw, t.nick, 'AWAY')
    assert away and params_of(away[0]) == ['gone'], f'no AWAY: {lw}'
    assert not from_nick(lp, t.nick, *cmds), f'watcher without the cap: {lp}'
    assert not from_nick(ln, t.nick, *cmds), f'watcher without away-notify: {ln}'

    t.send('AWAY')
    lw = drain(w)[0]
    away = from_nick(lw, t.nick, 'AWAY')
    assert away and params_of(away[0]) == [], f'no AWAY on return: {lw}'

    t.send('SETNAME :Watched Name')
    lw = drain(w)[0]
    assert from_nick(lw, t.nick, 'SETNAME'), f'no SETNAME: {lw}'

    t.send(f'MODE {t.nick} -x')                             # +x on connect
    lw, lp = drain(w, p)
    chg = from_nick(lw, t.nick, 'CHGHOST')
    assert len(chg) == 1, f'no CHGHOST: {lw}'
    assert not from_nick(lw, t.nick, 'QUIT', 'JOIN'), f'host change emulated: {lw}'
    assert not from_nick(lp, t.nick, *cmds), f'watcher without the cap: {lp}'

    r.send('AWAY :far away')
    lw = drain(w, t=1.2)[0]
    away = from_nick(lw, r.nick, 'AWAY')
    assert away and params_of(away[0]) == ['far away'], f'remote target: {lw}'

    w.send(f'MONITOR - {t.nick}')
    w.read(0.3)
    t.send('AWAY :again')
    lw = drain(w)[0]
    assert not from_nick(lw, t.nick, *cmds), f'removed watcher still told: {lw}'

@test
def extended_monitor_once_with_shared_channel():
    t = client('es', A, caps=[])
    w = client('ex', A, caps=EM_CAPS)
    join(f'#em{next(_n)}', t, w)
    w.send(f'MONITOR + {t.nick}')
    w.read(0.5)
    t.send('AWAY :here and there')
    lw = drain(w)[0]
    assert len(from_nick(lw, t.nick, 'AWAY')) == 1, f'not exactly one AWAY: {lw}'

@test
def extended_monitor_account():
    t = client('ea', A, caps=[])
    w = client('ey', A, caps=EM_CAPS)
    w.send(f'MONITOR + {t.nick}')
    w.read(0.5)
    f = Fake()
    try:
        uid = f.uid(t.nick)
        f.send(f':9 SASLSET a.test {uid} * * * emacct')
        lw = drain(w)[0]
        acct = from_nick(lw, t.nick, 'ACCOUNT')
        assert acct and params_of(acct[0]) == ['emacct'], f'no login: {lw}'
        f.send(f':9 SASLSET a.test {uid} * * * *')
        lw = drain(w)[0]
        acct = from_nick(lw, t.nick, 'ACCOUNT')
        assert acct and params_of(acct[0]) == ['*'], f'no logout: {lw}'
    finally:
        f.close()

# --- draft/pre-away ---

PRE_AWAY = 'draft/pre-away'
NOT_PRESENT = 'Not present'     # what clients without the cap see for AWAY *

# the reason in the RPL_AWAY that c gets from WHOIS nick, or None
def whois_away(c, nick):
    pos = len(c.log)
    c.send(f'WHOIS {nick}')
    c.wait(' 318 ')
    away = find(c.log[pos:], lambda l: cmd_of(l) == '301')
    return params_of(away[0])[2] if away else None

# the lines c got before RPL_WELCOME
def before_welcome(c):
    return c.log[:next(i for i, l in enumerate(c.log) if cmd_of(l) == '001')]

@test
def pre_away_before_cap_end():
    assert PRE_AWAY in CAPS, f'{PRE_AWAY} not offered: {CAPS}'
    o = client('po', A, caps=[])
    r = client('pr', B, caps=[])

    # with the cap, AWAY is accepted before registration and the user
    # starts out away, on b.test too
    t = client('pa', A, caps=[PRE_AWAY], pre=['AWAY :out to lunch'])
    assert t.acked == [PRE_AWAY], f'cap not acked: {t.log}'
    pre = before_welcome(t)
    assert find(pre, lambda l: cmd_of(l) == '306'), f'no RPL_NOWAWAY: {pre}'
    time.sleep(0.5)
    assert whois_away(o, t.nick) == 'out to lunch', f'not away: {o.log[-8:]}'
    assert whois_away(r, t.nick) == 'out to lunch', f'not away on b.test: {r.log[-8:]}'

    # AWAY with no reason before registration takes it back
    t = client('pa', A, caps=[PRE_AWAY], pre=['AWAY :brb', 'AWAY'])
    pre = before_welcome(t)
    assert find(pre, lambda l: cmd_of(l) == '305'), f'no RPL_UNAWAY: {pre}'
    assert whois_away(o, t.nick) is None, f'still away: {o.log[-8:]}'

    # without it, AWAY is still unknown until registration
    u = client('pn', A, caps=[], pre=['AWAY :too early'])
    pre = before_welcome(u)
    assert find(pre, lambda l: cmd_of(l) == '421' and params_of(l)[1] == 'AWAY'), \
        f'no ERR_UNKNOWNCOMMAND: {pre}'
    assert not find(u.log, lambda l: cmd_of(l) == '306'), f'set away: {u.log}'
    assert whois_away(o, u.nick) is None, f'away without the cap: {o.log[-8:]}'

@test
def pre_away_star():
    t = client('ps', A, caps=[PRE_AWAY], pre=['AWAY *'])
    x = client('px', A, caps=[PRE_AWAY, 'away-notify'])     # sees *
    y = client('py', A, caps=['away-notify'])               # sees NOT_PRESENT
    z = client('pz', B, caps=['away-notify'])               # same, on b.test
    want = {x: '*', y: NOT_PRESENT, z: NOT_PRESENT}
    time.sleep(0.5)

    # RPL_AWAY in WHOIS and for a PRIVMSG
    for c, w in want.items():
        got = whois_away(c, t.nick)
        assert got == w, f'{c.nick} WHOIS: {got!r}, wanted {w!r}'
    y.send(f'PRIVMSG {t.nick} :hello?')
    away = find(y.read(0.8), lambda l: cmd_of(l) == '301')
    assert away and params_of(away[0])[2] == NOT_PRESENT, f'PRIVMSG: {y.log[-5:]}'

    # away-notify on joining a channel while away, then for AWAY * sent
    # after registration
    chan = f'#pre{next(_n)}'
    join(chan, x, y, z)
    for step in (f'JOIN {chan}', 'AWAY *'):
        t.send(step)
        for c, lines in zip(want, drain(*want, t=1.2)):
            away = from_nick(lines, t.nick, 'AWAY')
            assert len(away) == 1 and params_of(away[0]) == [want[c]], \
                f'{step}: {c.nick} got {lines}'
        if step.startswith('JOIN'):
            t.send('AWAY')
            drain(t, *want)

@test
def pre_away_monitor_online():
    tn = nick('pm')
    w1 = client('pw', A, caps=[])
    w2 = client('pw', B, caps=[])
    for w in (w1, w2):
        w.send(f'MONITOR + {tn}')
    drain(w1, w2)
    C(tn, A, caps=[PRE_AWAY], pre=['AWAY :not here yet'])
    for l in drain(w1, w2, t=1.2):
        assert find(l, lambda x: cmd_of(x) == '730' and tn in x), \
            f'no 730 for a user away from the start: {l}'

# --- Account: built-in services on c.test ---
#
# c.test isn't linked to a.test or b.test. It loads Account, which makes it
# its own SASL agent and checks accounts against an identity provider. Here
# that's a fake LDAP server (PLAIN binds) and a fake OAuth 2.0 token
# introspection endpoint (OAUTHBEARER), both run by these tests.

import base64, json, hmac, threading, http.server, socketserver

C_PORT = int(os.environ.get('JUNO_TEST_C') or 0)
C_TS6 = int(os.environ.get('JUNO_TEST_C_TS6') or 0)
C_LOG = os.environ.get('JUNO_TEST_C_LOG', '')
LDAP_PORT = int(os.environ.get('JUNO_TEST_LDAP') or 0)
OAUTH_PORT = int(os.environ.get('JUNO_TEST_OAUTH') or 0)

LONG_PASSWORD = 'x' * 320          # base64 of the PLAIN message is > 400
LDAP_ACCOUNTS = {
    'uid=alice,ou=people,dc=example,dc=test': 'app-password-1',
    'uid=bob,ou=people,dc=example,dc=test':   'app-password-2',
    'uid=carol,ou=people,dc=example,dc=test': 'app-password-3',
    'uid=dave,ou=people,dc=example,dc=test':  'app-password-4',
    'uid=longpw,ou=people,dc=example,dc=test': LONG_PASSWORD,
    'uid=erin,ou=people,dc=example,dc=test':  'app-password-5',
    'uid=guessme,ou=people,dc=example,dc=test': 'app-password-6',
    'uid=lookup,ou=people,dc=example,dc=test': 'lookup-password',
}
LDAP_BINDS = []                     # DNs juno bound as
LDAP_SEARCHES = []                  # (base, attribute, value) juno searched for
LDAP_LOOKUPS = []                   # entries juno looked up by DN
TOKENS = {
    'good-token':  {'active': True, 'username': 'alice@example.test', 'client_id': 'juno'},
    'app-token':   {'active': True, 'username': 'bob@example.test', 'client_id': 'webapp'},
    'other-token': {'active': True, 'username': 'alice@example.test', 'client_id': 'evil'},
    'old-token':   {'active': False},
}

# BER, just enough for an LDAP simple bind and an (attribute=value) search
def ber(tag, content):
    n = len(content)
    if n < 0x80:
        head = bytes([n])
    else:
        x = n.to_bytes((n.bit_length() + 7) // 8, 'big')
        head = bytes([0x80 | len(x)]) + x
    return bytes([tag]) + head + content

def ber_read(b, i):
    tag, n, i = b[i], b[i + 1], i + 2
    if n & 0x80:
        k = n & 0x7f
        n, i = int.from_bytes(b[i:i + k], 'big'), i + k
    return tag, b[i:i + n], i + n

class FakeLDAP(socketserver.BaseRequestHandler):
    def handle(s):
        buf = b''
        bound = False               # entries are hidden until someone binds
        s.request.settimeout(10)
        while True:
            try:
                d = s.request.recv(65536)
            except OSError:
                return
            if not d:
                return
            buf += d
            while len(buf) > 2:
                try:
                    _, msg, end = ber_read(buf, 0)
                except IndexError:
                    break
                if end > len(buf):
                    break
                buf = buf[end:]
                _, msgid, i = ber_read(msg, 0)
                op, body, _ = ber_read(msg, i)
                if op == 0x42:              # unbind
                    return
                if op == 0x63:              # search for (attribute=value),
                    _, base, j = ber_read(body, 0)  # or look up one entry
                    _, scope, j = ber_read(body, j)
                    for _ in range(4):      # aliases, limits, typesOnly
                        _, _, j = ber_read(body, j)
                    kind, flt, _ = ber_read(body, j)
                    base = base.decode()
                    if scope == b'\x00' and kind == 0x87:   # (objectClass=*)
                        LDAP_LOOKUPS.append(base)
                        dn = base.lower()
                        value = dn.split(',')[0].split('=')[-1]
                        missing = 32        # noSuchObject
                    else:
                        _, attr, k = ber_read(flt, 0)
                        _, value, _ = ber_read(flt, k)
                        attr, value = attr.decode(), value.decode()
                        LDAP_SEARCHES.append((base, attr, value))
                        dn = f'{attr}={value.lower()},{base}'
                        missing = 0 if kind == 0xa3 else 53
                    # "dirdown" stands for a directory that can't answer.
                    # entries are hidden from anyone who hasn't bound.
                    found = bound and dn in LDAP_ACCOUNTS
                    code = 52 if value.lower() == 'dirdown' else \
                        0 if found else missing
                    if not code and found:
                        s.request.sendall(ber(0x30, ber(0x02, msgid) + ber(0x64,
                            ber(0x04, dn.encode()) + ber(0x30, b''))))
                    s.request.sendall(ber(0x30, ber(0x02, msgid) + ber(0x65,
                        ber(0x0a, bytes([code])) + ber(0x04, b'') + ber(0x04, b''))))
                    continue
                if op != 0x60:              # otherwise, only binds
                    continue
                _, _, j = ber_read(body, 0)             # version
                _, dn, j = ber_read(body, j)            # name
                _, pw, j = ber_read(body, j)            # simple
                dn, pw = dn.decode(), pw.decode()
                LDAP_BINDS.append(dn)
                code = 0 if LDAP_ACCOUNTS.get(dn) == pw else 49
                bound = code == 0
                resp = ber(0x61, ber(0x0a, bytes([code])) + ber(0x04, b'') +
                       ber(0x04, b''))
                s.request.sendall(ber(0x30, ber(0x02, msgid) + resp))

class FakeTokens(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a):
        pass

    def do_POST(s):
        good = 'Basic ' + base64.b64encode(b'juno:juno-secret').decode()
        n = int(s.headers.get('Content-Length') or 0)
        form = dict(p.split('=', 1) for p in s.rfile.read(n).decode().split('&') if '=' in p)
        if s.path != '/oauth2/token/introspect' or s.headers.get('Authorization') != good:
            s.send_response(401)
            s.end_headers()
            return
        body = json.dumps(TOKENS.get(form.get('token'), {'active': False})).encode()
        s.send_response(200)
        s.send_header('Content-Type', 'application/json')
        s.send_header('Content-Length', str(len(body)))
        s.end_headers()
        s.wfile.write(body)

def serve(server):
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()

if C_PORT:
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    serve(socketserver.ThreadingTCPServer(('127.0.0.1', LDAP_PORT), FakeLDAP))
    serve(http.server.ThreadingHTTPServer(('127.0.0.1', OAUTH_PORT), FakeTokens))

def need_c():
    if not C_PORT:
        raise Skip('no c.test')

def b64(data):
    return base64.b64encode(data if isinstance(data, bytes) else data.encode()).decode()

# AUTHENTICATE with a message, split in 400-byte chunks the way clients do
def authenticate(s, data):
    enc = b64(data)
    chunks = [enc[i:i + 400] for i in range(0, len(enc), 400)] or ['+']
    if len(chunks[-1]) == 400:
        chunks.append('+')
    for c in chunks:
        s.sendall(f'AUTHENTICATE {c}\r\n'.encode())
    return raw_read(s, 2)

def numerics(lines, *nums):
    return [l for l in lines if len(l.split(' ')) > 1 and l.split(' ')[1] in nums]

def c_sasl(mech):
    s = raw(C_PORT)
    return s, sasl_start(s, mech)

@test
def account_mechanisms_offered():
    need_c()
    s = raw(C_PORT)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    assert find(ls, lambda l: ' LS ' in l and 'sasl=EXTERNAL,OAUTHBEARER,PLAIN' in l), \
        f'sasl value on c.test: {ls}'

@test
def account_plain_login():
    need_c()
    s, ls = c_sasl('PLAIN')
    assert 'AUTHENTICATE +' in ls, f'no empty challenge: {ls}'
    ls = authenticate(s, '\0alice\0app-password-1')
    assert numerics(ls, '900') and 'alice' in numerics(ls, '900')[0], f'no RPL_LOGGEDIN: {ls}'
    assert numerics(ls, '903'), f'no RPL_SASLSUCCESS: {ls}'
    assert 'uid=alice,ou=people,dc=example,dc=test' in LDAP_BINDS, LDAP_BINDS

    # still logged in once registered
    s.sendall(b'CAP END\r\n')
    ls = raw_read(s, 1.5)
    me = params_of(numerics(ls, '001')[0])[0]
    s.sendall(f'WHOIS {me}\r\n'.encode())
    ls = raw_read(s, 1)
    assert find(numerics(ls, '330'), lambda l: params_of(l)[2] == 'alice'), \
        f'not logged in after registering: {ls}'

@test
def account_plain_wrong_password():
    need_c()
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, '\0alice\0wrong')
    assert numerics(ls, '904') and not numerics(ls, '900', '903'), ls

@test
def account_plain_authzid_must_match():
    need_c()
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, 'bob\0alice\0app-password-1')
    assert numerics(ls, '904') and not numerics(ls, '900'), ls

@test
def account_plain_long_message():
    need_c()
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, '\0longpw\0' + LONG_PASSWORD)
    assert numerics(ls, '903'), f'chunked PLAIN failed: {ls}'

@test
def account_secrets_not_logged():
    need_c()
    if not C_LOG:
        raise Skip('no c.test log')
    with open(C_LOG, 'rb') as fh:
        log = fh.read().decode('utf-8', 'replace')
    for secret in ('app-password-1', 'juno-secret', 'good-token'):
        assert secret not in log, f'{secret} is in the log'

@test
def account_oauthbearer_login():
    need_c()
    s, ls = c_sasl('OAUTHBEARER')
    assert 'AUTHENTICATE +' in ls, ls
    ls = authenticate(s, 'n,,\x01auth=Bearer good-token\x01\x01')
    assert find(numerics(ls, '900'), lambda l: 'alice' in l), ls
    assert numerics(ls, '903'), ls

@test
def account_oauthbearer_other_allowed_client():
    # a token another allowed client got logs in too: one account everywhere
    need_c()
    s, ls = c_sasl('OAUTHBEARER')
    ls = authenticate(s, 'n,a=bob,\x01auth=Bearer app-token\x01\x01')
    assert find(numerics(ls, '900'), lambda l: 'bob' in l), ls

@test
def account_oauthbearer_rejected():
    need_c()
    for token in ('other-token', 'old-token', 'nonsense'):
        s, ls = c_sasl('OAUTHBEARER')
        ls = authenticate(s, f'n,,\x01auth=Bearer {token}\x01\x01')
        err = b64('{"status":"invalid_token"}')
        assert f'AUTHENTICATE {err}' in ls, f'{token}: no error challenge: {ls}'
        assert not numerics(ls, '900', '903'), f'{token} logged in: {ls}'
        s.sendall(b'AUTHENTICATE AQ==\r\n')
        ls = raw_read(s, 1)
        assert numerics(ls, '904'), f'{token}: no ERR_SASLFAIL: {ls}'

@test
def account_unknown_mechanism():
    need_c()
    s, ls = c_sasl('SCRAM-SHA-256')
    assert find(numerics(ls, '908'), lambda l: 'EXTERNAL,OAUTHBEARER,PLAIN' in l), ls
    assert numerics(ls, '904'), ls

@test
def account_external_without_certificate():
    need_c()
    s, ls = c_sasl('EXTERNAL')
    assert numerics(ls, '904'), ls

@test
def account_reauthenticate():
    need_c()
    c = C(nick('ra'), C_PORT, caps=['sasl', 'account-notify'])
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0alice\0app-password-1'))
    c.wait(' 903 ')
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0bob\0app-password-2'))
    l = c.wait(' 900 ')
    assert 'bob' in l, l
    c.send(f'WHOIS {c.nick}')
    l = c.wait(' 330 ')
    assert params_of(l)[2] == 'bob', l

# log a client on c.test in as alice, returning it
def c_alice(base='cm', caps=('sasl',)):
    c = C(nick(base), C_PORT, caps=list(caps))
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0alice\0app-password-1'))
    c.wait(' 903 ')
    return c

# --- oper by account ---
#
# on c.test, the byaccount block lists CAROL (to check case), with no password.
# the elsewhere block lists dave, but only from a host test clients don't have.

# register on c.test, logged in with SASL PLAIN while registering. returns the
# socket, the client's nick and what it got once registered.
def c_register_as(act, password):
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, f'\0{act}\0{password}')
    assert numerics(ls, '903'), f'{act}: no RPL_SASLSUCCESS: {ls}'
    s.sendall(b'CAP END\r\n')
    ls = raw_read(s, 2)
    assert numerics(ls, '001'), f'{act}: not registered: {ls}'
    return s, params_of(numerics(ls, '001')[0])[0], ls

@test
def oper_by_account_at_registration():
    need_c()
    s, me, ls = c_register_as('carol', 'app-password-3')
    got = numerics(ls, '381')
    assert got, f'no RPL_YOUREOPER: {ls}'
    assert ls.index(got[0]) > ls.index(numerics(ls, '001')[0]), \
        f'opered before the welcome: {ls}'
    assert find(ls, lambda l: cmd_of(l) == 'MODE' and params_of(l)[0] == me
                and 'o' in params_of(l)[1]), f'no +o: {ls}'
    w = C(nick('ow'), C_PORT)
    assert whois_oper(w, me), 'not an IRC operator in WHOIS'

@test
def oper_by_account_on_reauthentication():
    need_c()
    c = C(nick('or'), C_PORT, caps=['sasl'])
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0bob\0app-password-2'))
    c.wait(' 903 ')
    assert not find(c.read(1), lambda l: ' 381 ' in l), \
        f'opered as bob: {c.log}'

    mark = len(c.log)
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0carol\0app-password-3'))
    c.wait(' 903 ')
    c.read(0.5)
    assert find(c.log[mark:], lambda l: ' 381 ' in l), \
        f'not opered: {c.log[mark:]}'
    assert find(c.log[mark:], umode(c, '+o')), f'no +o: {c.log[mark:]}'

    # switching to an unlisted account doesn't deoper
    mark = len(c.log)
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0bob\0app-password-2'))
    c.wait(' 903 ')
    c.read(1)
    assert not find(c.log[mark:], umode(c, '-o')), f'deopered: {c.log[mark:]}'
    w = C(nick('ow'), C_PORT)
    assert whois_oper(w, c.nick), 'not an IRC operator after switching accounts'

@test
def oper_by_account_not_for_unlisted_account():
    need_c()
    s, me, ls = c_register_as('bob', 'app-password-2')
    ls += raw_read(s, 1)
    assert not numerics(ls, '381'), f'opered: {ls}'
    w = C(nick('ow'), C_PORT)
    assert not whois_oper(w, me), 'an IRC operator in WHOIS'

@test
def oper_by_account_not_from_other_host():
    need_c()
    s, me, ls = c_register_as('dave', 'app-password-4')
    ls += raw_read(s, 1)
    assert not numerics(ls, '381'), f'opered from a host not listed: {ls}'
    w = C(nick('ow'), C_PORT)
    assert not whois_oper(w, me), 'an IRC operator in WHOIS'

@test
def oper_by_account_block_refuses_oper():
    need_c()
    c = C(nick('oo'), C_PORT)
    c.send('OPER byaccount anything')
    l = wait_for(c, lambda l: ' 491 ' in l or ' 381 ' in l)
    assert l and ' 491 ' in l, f'OPER with an account-only block: {c.log[-5:]}'
    assert not find(c.read(1), lambda l: ' 381 ' in l), c.log[-5:]

@test
def oper_by_account_password_block_still_works():
    need_c()
    c = C(nick('op'), C_PORT)
    c.send('OPER admin test')
    assert wait_for(c, lambda l: ' 381 ' in l), f'OPER admin failed: {c.log[-5:]}'

# the salted oper block has a PBKDF2 hash from utils::hash_password(), the
# kind bin/mkpasswd makes; it's checked in a worker process.
@test
def oper_with_salted_password():
    c = C(nick('os'))
    c.send('OPER salted wrong')
    l = wait_for(c, lambda l: ' 491 ' in l or ' 381 ' in l)
    assert l and ' 491 ' in l, f'OPER with a wrong salted password: {c.log[-5:]}'
    c.send('OPER salted salted-test')
    l = wait_for(c, lambda l: ' 491 ' in l or ' 381 ' in l)
    assert l and ' 381 ' in l, f'OPER with a salted password: {c.log[-5:]}'

@test
def oper_with_unsalted_password_still_compares():
    c = C(nick('ou'))
    c.send('OPER admin tes')
    l = wait_for(c, lambda l: ' 491 ' in l or ' 381 ' in l)
    assert l and ' 491 ' in l, f'OPER with a prefix of the password: {c.log[-5:]}'

# the test configuration is made with the default umask, so if it can be
# read by others, the server should have said so at start-up.
@test
def warns_about_readable_config():
    if not LOG:
        raise Skip('JUNO_TEST_LOG is not set')
    run = os.path.dirname(os.path.dirname(os.path.dirname(LOG)))
    conf = os.path.join(run, 'etc', 'ircd.conf')
    if not os.stat(conf).st_mode & 0o044:
        raise Skip('ircd.conf is not readable by others here')
    log = log_since(0)
    assert f'{conf} is readable by' in log, 'no warning about ircd.conf'
    assert 'class.conf is readable by' in log, 'no warning about class.conf'

ACCT_FP = hashlib.sha256(b'a test certificate').hexdigest()

@test
def account_certfp_commands():
    need_c()
    anon = C(nick('ca'), C_PORT)
    anon.send(f'CERTFP ADD {ACCT_FP}')
    assert 'logged in' in anon.wait('NOTICE'), anon.log[-3:]

    c = c_alice()
    c.send(f'CERTFP ADD {ACCT_FP}')
    assert 'Added' in c.wait(ACCT_FP), c.log[-3:]
    c.send('CERTFP ADD nothex')
    assert 'not a certificate' in c.wait('NOTICE'), c.log[-3:]
    c.send('CERTFP LIST')
    ls = c.read(1)
    assert find(ls, lambda l: ' 760 ' in l and params_of(l)[1:3] == ['alice', ACCT_FP]), ls
    assert find(ls, lambda l: ' 761 ' in l), ls

# fake6.test linked to c.test. returns it and our agent's TS6 UID.
def c_fake6():
    f = Fake6(C_TS6)
    assert f.ready, f'TS6 link to c.test failed: {f.log}'
    return f, f.uid('SaslServ')

# a line a fake server got, whether already read or still coming
def seen(f, pred):
    return (find(f.log, pred) or [f.wait(pred)])[-1]

def ts6_sasl(f, agent, uid, mode, *args):
    f.send(f':9ZZ ENCAP c.test SASL {uid} {agent} {mode} ' + ' '.join(args))

@test
def account_ts6_external():
    need_c()
    fp = hashlib.sha256(b'another test certificate').hexdigest()
    c = c_alice()
    c.send(f'CERTFP ADD {fp}')
    c.wait(fp)
    f, agent = c_fake6()
    try:
        assert find(f.log, lambda l: 'MECHLIST' in l and 'OAUTHBEARER' in l), \
            'no MECHLIST in the burst'
        uid = '9ZZAAAAAX'
        ts6_sasl(f, agent, uid, 'H', 'some.host', '127.0.0.1')
        ts6_sasl(f, agent, uid, 'S', 'EXTERNAL', fp)
        l = f.wait(lambda l: f' SASL {agent} {uid} C ' in l)
        assert l and l.endswith(' C +'), f'no challenge: {f.log[-5:]}'
        ts6_sasl(f, agent, uid, 'C', '+')
        l = seen(f, lambda l: ' SVSLOGIN ' in l)
        assert l and l.split()[-5:] == [uid, '*', '*', '*', 'alice'], f'SVSLOGIN: {l}'
        l = seen(f, lambda l: f' SASL {agent} {uid} D ' in l)
        assert l and l.endswith(' D S'), f'not done: {f.log[-5:]}'
    finally:
        f.close()

@test
def account_ts6_plain_failure():
    need_c()
    f, agent = c_fake6()
    try:
        uid = '9ZZAAAAAY'
        ts6_sasl(f, agent, uid, 'S', 'PLAIN')
        f.wait(lambda l: f' SASL {agent} {uid} C +' in l)
        ts6_sasl(f, agent, uid, 'C', b64('\0alice\0nope'))
        l = seen(f, lambda l: f' SASL {agent} {uid} D ' in l)
        assert l and l.endswith(' D F'), f'not failed: {f.log[-5:]}'
        assert not find(f.log, lambda l: f'SVSLOGIN {uid}' in l), 'logged in anyway'
    finally:
        f.close()

@test
def account_login_reaches_ts6():
    need_c()
    f, agent = c_fake6()
    try:
        c = C(nick('ct'), C_PORT, caps=['sasl'])
        cuid = f.uid(c.nick)
        c.send('AUTHENTICATE PLAIN')
        c.wait('AUTHENTICATE +')
        c.send('AUTHENTICATE ' + b64('\0alice\0app-password-1'))
        c.wait(' 903 ')
        l = seen(f, lambda l: f' SU {cuid} alice' in l)
        assert l, f'no ENCAP * SU: {f.log[-5:]}'

        # someone who logged in before registering is introduced logged in
        s = raw(C_PORT)
        sasl_start(s, 'PLAIN')
        authenticate(s, '\0bob\0app-password-2')
        s.sendall(b'CAP END\r\n')
        l = seen(f, lambda l: cmd_of(l) == 'EUID' and params_of(l)[9] == 'bob')
        assert l, f'EUID without the account: {f.log[-5:]}'
    finally:
        f.close()

@test
def account_services_not_sent_over_jelp():
    # each server running Account has its own SaslServ and NickServ, which
    # other juno servers never hear about. accounts don't go over this
    # plaintext link either: fake.test's connect block doesn't allow it.
    need_c()
    f = Fake(C_PORT)
    try:
        assert f.ready, f'JELP link to c.test failed: {f.log}'
        f.read(1.5)
        for n in ('SaslServ', 'NickServ'):
            assert not find(f.log, lambda l: cmd_of(l) == 'UID' and
                            params_of(l)[3] == n), f'{n} sent over JELP: {f.log}'
        assert not find(f.log, lambda l: cmd_of(l) in ('ACCT', 'ACCTINFO', 'ACCTDEL')), \
            f'accounts sent over a plaintext link: {f.log}'
    finally:
        f.close()

# --- RELOAD BY SIGNAL (last: it reloads the first server) ---

# --- account registration ---
#
# c.test allows registration without TLS, and has LDAP. d.test has no identity
# provider: only local passwords, registered through a fake hook, over TLS.

D_PORT = int(os.environ.get('JUNO_TEST_D') or 0)
D_SSL = int(os.environ.get('JUNO_TEST_D_SSL') or 0)
HOOK_PORT = int(os.environ.get('JUNO_TEST_HOOK') or 0)
HOOK_CALLS = []                     # (body, signature ok) the hook received

class FakeHook(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a):
        pass

    def answer(s, status, obj):
        body = json.dumps(obj).encode()
        s.send_response(status)
        s.send_header('Content-Type', 'application/json')
        s.send_header('Content-Length', str(len(body)))
        s.end_headers()
        s.wfile.write(body)

    def do_POST(s):
        n = int(s.headers.get('Content-Length') or 0)
        raw_body = s.rfile.read(n)
        want = 'sha256=' + hmac.new(b'hook-secret', raw_body, hashlib.sha256).hexdigest()
        good = hmac.compare_digest(s.headers.get('X-Juno-Signature', ''), want)
        info = json.loads(raw_body)
        HOOK_CALLS.append((info, good))
        if s.path != '/register' or not good:
            return s.answer(401, {'ok': False, 'code': 'TEMPORARILY_UNAVAILABLE'})
        act = info.get('account', '')
        if info.get('action') == 'delete':
            if act.startswith('keep'):
                return s.answer(200, {'ok': False, 'message': 'That one stays'})
            return s.answer(200, {'ok': True})
        if act.startswith('taken'):
            return s.answer(200, {'ok': False, 'code': 'ACCOUNT_EXISTS',
                                  'message': 'That name is taken in the directory'})
        if act.startswith('slow'):
            time.sleep(4)
        s.answer(200, {'ok': True,
                       'message': 'Finish setting up at https://example.org/welcome'})

if D_PORT:
    serve(http.server.ThreadingHTTPServer(('127.0.0.1', HOOK_PORT), FakeHook))

def tls(port):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    s = ctx.wrap_socket(socket.create_connection(('127.0.0.1', port)))
    s.settimeout(0.2)
    return s

# a connection that registers an account before connection registration.
# returns the socket, its nick and what REGISTER got back.
def register(port, args, base='rg', sock=None, t=2):
    s = sock or raw(port)
    n = nick(base)
    s.sendall(f'CAP LS 302\r\nNICK {n}\r\nUSER u 0 * :r\r\n'
              'CAP REQ :draft/account-registration\r\n'.encode())
    raw_read(s, 0.8)
    s.sendall(f'REGISTER {args}\r\n'.encode())
    return s, n, raw_read(s, t)

def reg_reply(ls, *what):
    return find(ls, lambda l: cmd_of(l) in ('REGISTER', 'FAIL') and
                all(w in params_of(l) for w in what))

# PLAIN on a fresh connection
def plain_ok(port, act, password):
    s = raw(port)
    sasl_start(s, 'PLAIN')
    return bool(numerics(authenticate(s, f'\0{act}\0{password}'), '903'))

@test
def account_register_capability():
    need_c()
    s = raw(C_PORT)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    assert find(ls, lambda l: 'draft/account-registration=before-connect,'
                'custom-account-name,min-password-length=8' in l), ls

    # before connect, named for the nick, then logged in once registered
    s, n, ls = register(C_PORT, '* * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS', n), f'no REGISTER SUCCESS: {ls}'
    assert find(numerics(ls, '900'), lambda l: params_of(l)[2] == n), ls
    s.sendall(b'CAP END\r\n')
    ls = raw_read(s, 1.5)
    s.sendall(f'WHOIS {n}\r\n'.encode())
    ls = raw_read(s, 1)
    assert find(numerics(ls, '330'), lambda l: params_of(l)[2] == n), ls
    assert plain_ok(C_PORT, n, 'hunter2hunter2'), 'PLAIN with the new password'
    assert not plain_ok(C_PORT, n, 'hunter3hunter3'), 'PLAIN with a wrong password'

    # after connect, with a custom name and an email
    c = client('ra', C_PORT, caps=['draft/account-registration'])
    act = nick('custom')
    c.send(f'REGISTER {act} someone@example.org correct-horse')
    c.wait(' 900 ')
    assert find(c.log, lambda l: 'REGISTER SUCCESS' in l and params_of(l)[1] == act), \
        c.log[-5:]
    assert plain_ok(C_PORT, act, 'correct-horse')

    # one per connection: it's logged in now
    c.send(f'REGISTER {nick("again")} * correct-horse')
    l = c.wait('FAIL REGISTER')
    assert 'ALREADY_AUTHENTICATED' in l, l

@test
def account_register_refused():
    need_c()
    s, n, ls = register(C_PORT, '* * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS', n), ls
    online = c_alice('rf')                      # logged in to alice, from LDAP
    cases = [
        (f'{n.upper()} * hunter2hunter2', 'ACCOUNT_EXISTS'),
        ('alice * hunter2hunter2', 'ACCOUNT_EXISTS'),
        ('bad!name * hunter2hunter2', 'BAD_ACCOUNT_NAME'),
        ('reserved * hunter2hunter2', 'BAD_ACCOUNT_NAME'),
        ('Staff-Bob * hunter2hunter2', 'BAD_ACCOUNT_NAME'),   # matches staff-*
        ('ChanServ * hunter2hunter2', 'BAD_ACCOUNT_NAME'),    # matches *Serv
        ('carol * hunter2hunter2', 'BAD_ACCOUNT_NAME'),   # an oper block's account
        ('nickserv * hunter2hunter2', 'BAD_ACCOUNT_NAME'),
        (f'{nick("w")} * short', 'WEAK_PASSWORD'),
        (f'{nick("e")} not-an-email hunter2hunter2', 'INVALID_EMAIL'),
    ]
    for args, code in cases:
        _, _, ls = register(C_PORT, args)
        assert reg_reply(ls, code), f'{args}: no {code}: {ls}'
        assert not numerics(ls, '900'), f'{args}: logged in: {ls}'

    # a wildcard only covers what it matches
    act = nick('staffer')
    _, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS', act), ls
    s = raw(C_PORT)
    sasl_start(s, 'PLAIN')
    ls = authenticate(s, f'\0nobody-here\0hunter2hunter2')
    assert numerics(ls, '904'), ls

    # VERIFY: nothing is ever waiting
    s = raw(C_PORT)
    s.sendall(b'CAP LS 302\r\nCAP REQ :draft/account-registration\r\nVERIFY x 1234\r\n')
    assert find(raw_read(s, 1), lambda l: 'FAIL VERIFY INVALID_CODE' in l)

@test
def account_register_nickserv():
    need_c()
    c = client('ns', C_PORT)
    c.send('PRIVMSG NickServ :REGISTER nickserv-pw-1')
    l = c.wait('NOTICE')
    assert 'registered' in l and 'NickServ!' in l, l
    c.send(f'WHOIS {c.nick}')
    assert params_of(c.wait(' 330 '))[2] == c.nick.lower()
    assert plain_ok(C_PORT, c.nick, 'nickserv-pw-1')

    c.send('PRIVMSG NickServ :SET PASSWORD nickserv-pw-2')
    l = c.wait('NOTICE', t=8)
    assert 'changed' in l, l
    assert plain_ok(C_PORT, c.nick, 'nickserv-pw-2')
    assert not plain_ok(C_PORT, c.nick, 'nickserv-pw-1')

    d = client('ns', C_PORT)
    d.send('PRIVMSG NickServ :SET PASSWORD whatever-pw')
    assert 'logged in' in d.wait('NOTICE')

    if C_LOG:
        with open(C_LOG, 'rb') as fh:
            log = fh.read().decode('utf-8', 'replace')
        assert 'nickserv-pw' not in log, 'a password is in the log'

@test
def account_local_password_then_ldap():
    # alice is in LDAP. a local password is checked first; LDAP still works.
    need_c()
    c = c_alice('lp')
    c.send('PRIVMSG NickServ :SET PASSWORD local-alice-pw')
    assert 'changed' in c.wait('NOTICE', t=8)
    binds = len(LDAP_BINDS)
    assert plain_ok(C_PORT, 'alice', 'local-alice-pw'), 'local password'
    assert len(LDAP_BINDS) == binds, 'LDAP was asked about a good local password'
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'LDAP fallback'
    assert len(LDAP_BINDS) == binds + 1, LDAP_BINDS
    assert not plain_ok(C_PORT, 'alice', 'neither-one')

@test
def account_register_hook():
    if not D_PORT:
        raise Skip('no d.test')
    if not D_SSL:
        raise Skip('no TLS port (needs IO::Async::SSL and openssl)')

    # not over plaintext
    _, n, ls = register(D_PORT, '* * hunter2hunter2')
    assert reg_reply(ls, 'TEMPORARILY_UNAVAILABLE') and \
        find(ls, lambda l: 'TLS' in l), f'plaintext registration: {ls}'
    assert not HOOK_CALLS, HOOK_CALLS

    # the hook says no
    _, n, ls = register(D_SSL, '* * hunter2hunter2', base='taken', sock=tls(D_SSL))
    assert reg_reply(ls, 'ACCOUNT_EXISTS', n, 'That name is taken in the directory'), ls

    # the hook doesn't answer in time
    _, n, ls = register(D_SSL, '* * hunter2hunter2', base='slow', sock=tls(D_SSL), t=4)
    assert reg_reply(ls, 'TEMPORARILY_UNAVAILABLE', n), ls

    # the hook says yes: logged in, with its message
    _, n, ls = register(D_SSL, '* someone@example.org hunter2hunter2',
                        sock=tls(D_SSL))
    assert reg_reply(ls, 'SUCCESS', n), ls
    assert numerics(ls, '900'), ls
    assert find(ls, lambda l: 'NOTICE' in l and 'https://example.org/welcome' in l), ls
    info, good = HOOK_CALLS[-1]
    assert good, 'bad signature'
    assert info['account'] == n and info['email'] == 'someone@example.org', info
    assert info['ip'] == '127.0.0.1' and info['server'] == 'd.test', info
    assert 'hunter2hunter2' not in json.dumps(HOOK_CALLS), 'the hook saw a password'

    # local passwords with no identity provider at all
    assert plain_ok(D_PORT, n, 'hunter2hunter2'), 'local PLAIN'
    assert not plain_ok(D_PORT, n, 'wrong-password'), 'local PLAIN, wrong password'

    # two per IP: failures didn't count, so one more works, then no more
    _, n, ls = register(D_SSL, '* * hunter2hunter2', sock=tls(D_SSL))
    assert reg_reply(ls, 'SUCCESS', n), ls
    _, n, ls = register(D_SSL, '* * hunter2hunter2', sock=tls(D_SSL))
    assert reg_reply(ls, 'TEMPORARILY_UNAVAILABLE', n), f'not rate limited: {ls}'

# c.test's configuration file, and a way to change it and REHASH as an oper.
def c_conf():
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    return os.path.join(run, 'etc', 'ircd.conf')

def c_rehash(oper, text):
    with open(c_conf(), 'w') as f:
        f.write(text)
    oper.sendall(b'REHASH\r\n')
    raw_read(oper, 1.5)

@test
def account_register_checks_the_directory():
    # c.test has an LDAP directory. a name that's in it can't be registered
    # here, whether or not anyone is logged in to it. by default the name is
    # looked up at ldap_bind_dn, which is where a login would go.
    need_c()
    entry = 'uid={},ou=people,dc=example,dc=test'
    for name in ('erin', 'ERIN'):
        _, n, ls = register(C_PORT, f'{name} * hunter2hunter2')
        assert reg_reply(ls, 'ACCOUNT_EXISTS'), \
            f'{name} was registered over the directory account: {ls}'
    assert not plain_ok(C_PORT, 'erin', 'hunter2hunter2'), \
        'a local password was stored for a directory account'
    assert plain_ok(C_PORT, 'erin', 'app-password-5'), "the directory's password"
    assert entry.format('erin') in [b.lower() for b in LDAP_LOOKUPS], LDAP_LOOKUPS

    assert 'uid=lookup,ou=people,dc=example,dc=test' in LDAP_BINDS, \
        'the lookup was not made as ldap_search_dn'

    # the directory can't answer: nobody is registered on a guess
    _, n, ls = register(C_PORT, 'dirdown * hunter2hunter2')
    assert reg_reply(ls, 'TEMPORARILY_UNAVAILABLE'), ls
    assert not plain_ok(C_PORT, 'dirdown', 'hunter2hunter2')

    # a name the directory doesn't have is looked up, then registered
    _, n, ls = register(C_PORT, '* * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS', n), ls
    assert entry.format(n.lower()) in [b.lower() for b in LDAP_LOOKUPS], LDAP_LOOKUPS

    # ldap_search_base and ldap_search_filter override that, for a directory
    # whose bind name isn't the entry. here that's a user@domain bind, which
    # isn't a DN at all.
    conf = c_conf()
    with open(conf) as f:
        original = f.read()
    bind = "ldap_bind_dn         = 'uid=%s,ou=people,dc=example,dc=test'"
    assert bind in original, 'c.test is not set up as expected'
    upn = original.replace(bind, "ldap_bind_dn = '%s@example.test'")
    search = upn.replace("[ accounts ]", "[ accounts ]\n"
        "    ldap_search_base   = 'ou=people,dc=example,dc=test'\n"
        "    ldap_search_filter = '(uid=%s)'")
    oper, me, ls = c_register_as('carol', 'app-password-3')
    try:
        # with nothing to look names up with, registration is refused
        c_rehash(oper, upn)
        _, n, ls = register(C_PORT, '* * hunter2hunter2')
        assert reg_reply(ls, 'TEMPORARILY_UNAVAILABLE'), \
            f'registered with nowhere to look the name up: {ls}'
        assert not plain_ok(C_PORT, n, 'hunter2hunter2')

        # with ldap_search_base, the name is searched for there instead
        c_rehash(oper, search)
        lookups = len(LDAP_LOOKUPS)
        _, n, ls = register(C_PORT, 'erin * hunter2hunter2')
        assert reg_reply(ls, 'ACCOUNT_EXISTS'), f'erin, searched for: {ls}'
        assert ('ou=people,dc=example,dc=test', 'uid', 'erin') in \
            [(b, a, v.lower()) for b, a, v in LDAP_SEARCHES], LDAP_SEARCHES
        assert len(LDAP_LOOKUPS) == lookups, 'it looked at the bind DN too'
        _, n, ls = register(C_PORT, '* * hunter2hunter2')
        assert reg_reply(ls, 'SUCCESS', n), ls
        assert n.lower() in [v.lower() for _, _, v in LDAP_SEARCHES], LDAP_SEARCHES
    finally:
        c_rehash(oper, original)

@test
def password_login_survives_rehash():
    # a REHASH used to cut the server off from its account workers, so the
    # next password login or registration after one went unanswered.
    need_c()
    oper, me, ls = c_register_as('carol', 'app-password-3')
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'PLAIN before the REHASH'
    oper.sendall(b'REHASH\r\n')
    raw_read(oper, 1.5)
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'PLAIN after the REHASH'
    oper.sendall(b'PING :still-here\r\n')
    assert find(raw_read(oper, 1), lambda l: 'still-here' in l), 'the oper was cut off'

def cap_ls(port):
    s = raw(port)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    s.close()
    return ' '.join(ls)

@test
def account_registration_follows_rehash():
    # turning registration off and on, or changing what it asks for, takes
    # effect on REHASH. no module reload, no restart.
    need_c()
    conf = c_conf()
    with open(conf) as f:
        original = f.read()
    on, optional = 'register             = on', 'register_email_req   = off'
    assert on in original and optional in original, 'c.test is not set up as expected'
    oper, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), 'carol is not an oper'
    rehash = lambda text: c_rehash(oper, text)

    watcher = client('rw', C_PORT, caps=['cap-notify'])
    try:
        assert 'draft/account-registration=' in cap_ls(C_PORT)

        rehash(original.replace(on, 'register             = off'))
        assert 'draft/account-registration' not in cap_ls(C_PORT), \
            'still offered after REHASH with register = off'
        assert 'draft/account-registration' in watcher.wait(' DEL '), 'no CAP DEL'
        # (the capability is gone, so the refusal comes as a notice)
        _, n, ls = register(C_PORT, '* * hunter2hunter2')
        assert find(ls, lambda l: 'TEMPORARILY_UNAVAILABLE' in l), f'while off: {ls}'

        # back on, and with the email option left out: an address is required
        rehash(original.replace(optional, ''))
        assert 'email-required' in cap_ls(C_PORT), cap_ls(C_PORT)
        assert 'draft/account-registration' in watcher.wait(' NEW '), 'no CAP NEW'
        _, n, ls = register(C_PORT, '* * hunter2hunter2')
        assert reg_reply(ls, 'INVALID_EMAIL'), f'registered without an email: {ls}'
        _, n, ls = register(C_PORT, '* someone@example.org hunter2hunter2', t=5)
        assert reg_reply(ls, 'SUCCESS', n), f'with an email: {ls}'
        c = client('re', C_PORT)
        c.send('PRIVMSG NickServ :REGISTER nickserv-pw-9')
        assert 'email' in c.wait('NOTICE').lower(), 'NickServ registered without an email'
    finally:
        rehash(original)
    assert 'email-required' not in cap_ls(C_PORT), 'the original configuration is not back'

# --- SASL limits ---
#
# c.test has saslserv_plain_tls_only off and saslserv_ip_failures high, since
# most of these tests speak plaintext, all from 127.0.0.1. These turn them on
# with a REHASH, and put them back.

C_SSL = int(os.environ.get('JUNO_TEST_C_SSL') or 0)
TLS_ONLY = 'saslserv_plain_tls_only = off'
IP_LIMIT = 'saslserv_ip_failures    = 1000'

def c_limits(*replace):
    conf = c_conf()
    with open(conf) as f:
        original = f.read()
    assert TLS_ONLY in original and IP_LIMIT in original, \
        'c.test is not set up as expected'
    oper, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), 'carol is not an oper'
    text = original
    for old, new in replace:
        text = text.replace(old, new)
    c_rehash(oper, text)
    return lambda: c_rehash(oper, original)

# AUTHENTICATE PLAIN on a fresh connection: what it got, and whether it was
# asked for the message (so the exchange started).
def plain_start(sock=None):
    s = sock or raw(C_PORT)
    ls = sasl_start(s, 'PLAIN')
    return s, ls, asked(ls)

def asked(ls):
    return bool(find(ls, lambda l: l.startswith('AUTHENTICATE +')))

# a short backoff for these tests. a try takes a few seconds, so the first
# wait has to be longer than that, and failures have to be remembered longer.
BACKOFF = '\n    saslserv_backoff = 6\n    saslserv_backoff_max = 12'

# the notice that says to wait. returns how many seconds.
def waiting(ls, why):
    l = find(ls, lambda l: why in l)
    m = l and re.search(r'Try again in (\d+) seconds', l[0])
    assert m, f'no notice: {ls}'
    assert 0 < int(m[1]) <= 12, f'waiting too long: {l[0]}'
    return int(m[1])

@test
def sasl_plain_needs_tls():
    need_c()
    restore = c_limits((TLS_ONLY, 'saslserv_plain_tls_only = on'))
    try:
        # not offered, and refused with the mechanisms that are
        assert 'sasl=EXTERNAL,OAUTHBEARER ' in cap_ls(C_PORT) + ' ', \
            f'PLAIN offered without TLS: {cap_ls(C_PORT)}'
        s, ls, started = plain_start()
        assert not started, f'PLAIN started without TLS: {ls}'
        assert find(ls, lambda l: ' 908 ' in l and ' EXTERNAL,OAUTHBEARER ' in l), \
            f'no RPL_SASLMECHS without PLAIN: {ls}'
        assert numerics(ls, '904'), f'no ERR_SASLFAIL: {ls}'

        # other mechanisms are fine
        s, ls = c_sasl('OAUTHBEARER')
        assert asked(ls), f'OAUTHBEARER refused without TLS: {ls}'

        # over TLS, it's offered and works (if there's a TLS port)
        if C_SSL:
            s = tls(C_SSL)
            s.sendall(b'CAP LS 302\r\n')
            ls = ' '.join(raw_read(s, 1))
            assert 'sasl=EXTERNAL,OAUTHBEARER,PLAIN' in ls, f'over TLS: {ls}'
            s, ls, started = plain_start(tls(C_SSL))
            assert started, f'PLAIN refused over TLS: {ls}'
            ls = authenticate(s, '\0alice\0app-password-1')
            assert numerics(ls, '903'), f'PLAIN over TLS: {ls}'
    finally:
        restore()
    assert 'sasl=EXTERNAL,OAUTHBEARER,PLAIN' in cap_ls(C_PORT), \
        'the original configuration is not back'

@test
def sasl_account_backoff():
    # past saslserv_account_failures, an account has to wait, and the
    # directory isn't asked meanwhile, so guessing can't lock it out there.
    need_c()
    dn = 'uid=guessme,ou=people,dc=example,dc=test'
    restore = c_limits((IP_LIMIT, IP_LIMIT + BACKOFF +
        '\n    saslserv_account_failures = 2'))
    try:
        for _ in range(2):
            assert not plain_ok(C_PORT, 'guessme', 'wrong'), 'a wrong password worked'
        binds = LDAP_BINDS.count(dn)
        s, ls, started = plain_start()
        ls = authenticate(s, '\0guessme\0app-password-6')
        assert numerics(ls, '904') and not numerics(ls, '903'), \
            f'logged in while the account is waiting: {ls}'
        wait = waiting(ls, 'Too many failed logins for guessme')
        assert LDAP_BINDS.count(dn) == binds, 'the directory was asked anyway'
        assert plain_ok(C_PORT, 'alice', 'app-password-1'), \
            'another account had to wait'
        time.sleep(wait + 1)
        assert plain_ok(C_PORT, 'guessme', 'app-password-6'), \
            'still waiting after the backoff'
    finally:
        restore()

@test
def sasl_address_backoff():
    # past saslserv_ip_failures from one address, across connections, it has
    # to wait before trying any mechanism.
    need_c()
    restore = c_limits((IP_LIMIT, 'saslserv_ip_failures = 2' + BACKOFF))
    try:
        # 127.0.0.1 has failed plenty already, so this may not take two.
        for _ in range(3):
            s, ls, started = plain_start()
            if not started:
                break
            authenticate(s, '\0nobody-here\0wrong')
        assert not started, f'never had to wait: {ls}'
        assert numerics(ls, '904'), f'no ERR_SASLFAIL: {ls}'
        wait = waiting(ls, 'Too many failed logins from your address')
        s, ls = c_sasl('OAUTHBEARER')
        assert not asked(ls), f'OAUTHBEARER while waiting: {ls}'
        time.sleep(wait + 1)
        assert plain_ok(C_PORT, 'alice', 'app-password-1'), \
            'still waiting after the backoff'
    finally:
        restore()

# --- account administration ---
#
# e.test is linked to c.test, so c.test's accounts are logged in to from both.
# opers use ACCOUNTS on c.test, or NickServ from anywhere.

E_PORT = int(os.environ.get('JUNO_TEST_E') or 0)

def need_e():
    need_c()
    if not E_PORT:
        raise Skip('no e.test')

def c_log_size():
    with open(C_LOG, 'rb') as f:
        return len(f.read())

def c_log_since(pos):
    with open(C_LOG, 'rb') as f:
        return f.read()[pos:].decode('utf-8', 'replace')

# a client on c.test which registers a new account, and is logged in to it
def c_new_account(base, email='*', password='hunter2hunter2'):
    c = client(base, C_PORT, caps=['draft/account-registration'])
    act = nick(base)
    c.send(f'REGISTER {act} {email} {password}')
    c.wait(' 900 ', t=8)
    return c, act

# a client on port which logs in to an account after connecting
def logged_in(base, port, act, password='hunter2hunter2'):
    c = client(base, port, caps=['sasl'])
    assert 'sasl' in c.acked, f'no SASL on {port}'
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64(f'\0{act}\0{password}'))
    c.wait(' 903 ')
    return c

# the notices c got for a command, without formatting, up to one with until
def said(c, line, until, t=8):
    mark = len(c.log)
    c.send(line)
    wait_for(c, lambda l: cmd_of(l) == 'NOTICE' and until in l, t)
    return [params_of(l)[-1].replace('\x02', '').replace('*** Accounts: ', '')
            for l in c.log[mark:] if cmd_of(l) == 'NOTICE']

# whether c sees n logged in to an account in WHOIS
def whois_account(c, n):
    mark = len(c.log)
    c.send(f'WHOIS {n}')
    c.wait(' 318 ')
    return bool(find(c.log[mark:], lambda l: cmd_of(l) == '330'))

@test
def account_admin_needs_the_flag():
    need_e()
    c = client('an', C_PORT)
    for sub in ('LIST', 'SHOW alice', 'DELETE alice'):
        c.send(f'ACCOUNTS {sub}')
        l = wait_for(c, lambda l: ' 481 ' in l or 'Accounts:' in l)
        assert l and ' 481 ' in l, f'ACCOUNTS {sub} without the flag: {l}'
    e = client('an', E_PORT)
    for x in (c, e):
        for cmd in ('LIST', 'INFO alice', 'DROP alice'):
            ls = said(x, f'PRIVMSG NickServ :{cmd}', 'oper flag')
            assert find(ls, lambda l: 'need the accounts oper flag' in l), \
                f'NickServ {cmd} without the flag: {ls}'
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'alice is gone'

@test
def account_admin_list_and_show():
    need_e()
    c, act = c_new_account('ls', email='someone@example.org')
    fp = hashlib.sha256(act.encode()).hexdigest()
    c.send(f'CERTFP ADD {fp}')
    c.wait(fp)
    pos = c_log_size()
    o = oper('al', C_PORT)

    ls = said(o, f'ACCOUNTS LIST {act}', 'matching')
    assert f'{act}: password, 1 certificate; logged in from 1 client' in ls, ls
    assert f'1 account matching {act}' in ls, ls
    ls = said(o, 'ACCOUNTS LIST nobody-*', 'matching')
    assert '0 accounts matching nobody-*' in ls, ls

    ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
    assert find(ls, lambda l: l.startswith('Registered: ') and
                l.endswith(' from 127.0.0.1 on c.test')), ls
    for want in ('Email: someone@example.org', 'Certificates: 1',
                 f'Logged in: 1 client: {c.nick} (c.test)',
                 'Oper blocks: none', "Directory: doesn't have it"):
        assert want in ls, f'{want!r} not in {ls}'
    assert find(ls, lambda l: l.startswith(f'Certificate: {fp}, added ')), ls

    ls = said(o, 'ACCOUNTS SHOW carol', 'End of account')
    for want in ('Local password: none', 'Oper blocks: byaccount',
                 'Directory: has it'):
        assert want in ls, f'{want!r} not in {ls}'

    # NickServ, from the other server
    e = oper('al', E_PORT)
    ls = said(e, f'PRIVMSG NickServ :INFO {act}', 'End of account')
    assert 'Email: someone@example.org' in ls, ls
    ls = said(e, f'PRIVMSG NickServ :LIST {act}', 'matching')
    assert f'1 account matching {act}' in ls, ls

    log = c_log_since(pos)
    assert f'{o.nick} ' in log and f'listed accounts matching {act}' in log, log[-800:]
    assert f'looked up account {act}' in log, log[-800:]

@test
def account_delete_logs_out_everywhere():
    need_e()
    c, act = c_new_account('dl')
    e = logged_in('dl', E_PORT, act)
    w = client('dw', E_PORT)
    assert whois_account(w, e.nick), 'not logged in on e.test'
    o = oper('dl', C_PORT)
    pos = c_log_size()

    ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
    assert f'Account {act} deleted; 2 clients logged out' in ls, ls
    c.wait(' 901 ')
    e.wait(' 901 ')
    assert not whois_account(w, e.nick), 'still logged in on e.test'
    assert not whois_account(w, c.nick), 'still logged in on c.test'
    assert not plain_ok(C_PORT, act, 'hunter2hunter2'), 'the password still works'
    assert f'deleted account {act} (2 logged out)' in c_log_since(pos)

    # the name is held back, and what's left says when it went
    _, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'BAD_ACCOUNT_NAME'), f'registered again at once: {ls}'
    ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
    assert 'Local password: none' in ls and 'Logged in: no' in ls, ls
    assert find(ls, lambda l: l.startswith('Deleted: ') and o.nick in l), ls
    ls = said(o, f'ACCOUNTS DELETE {act}', 'known here')
    assert f'No account {act} is known here' in ls, ls

@test
def account_delete_deopers():
    # carol is in the directory, and both servers oper her by account.
    need_e()
    s, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), f'not opered on c.test: {ls}'
    e = logged_in('do', E_PORT, 'carol', 'app-password-3')
    assert find(e.log + e.read(1), lambda l: ' 381 ' in l), \
        f'not opered on e.test: {e.log[-5:]}'

    o = oper('do', E_PORT)
    ls = said(o, 'PRIVMSG NickServ :DROP carol', 'left in the directory')
    assert 'carol was left in the directory: there is no registration hook ' \
        'to remove it with, so it can still log in there' in ls, ls
    ls = raw_read(s, 2)
    assert numerics(ls, '901'), f'not logged out on c.test: {ls}'
    assert find(ls, lambda l: cmd_of(l) == 'MODE' and params_of(l) == [me, '-o']), \
        f'not deopered on c.test: {ls}'
    e.wait(' 901 ')
    assert find(e.log + e.read(1), umode(e, '-o')), f'not deopered on e.test: {e.log[-5:]}'
    w = client('dw', C_PORT)
    assert not whois_oper(w, me) and not whois_oper(w, e.nick)

    # still in the directory, so she can log in again
    s, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), f'not opered after logging in again: {ls}'

@test
def account_delete_while_split():
    need_e()
    c, act = c_new_account('sp')
    e = logged_in('sp', E_PORT, act)
    o = oper('sp', C_PORT)

    # split from e.test's side, so it doesn't link again until it's told to
    eo = oper('sp', E_PORT)
    eo.send('SQUIT c.test :split for a test')
    end = time.time() + 10
    while time.time() < end and linked(C_PORT, 'e.test', nick('lw')):
        time.sleep(0.5)
    assert not linked(C_PORT, 'e.test', nick('lw')), 'e.test did not split'
    pos = c_log_size()
    try:
        ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
        assert f'Account {act} deleted; 1 client logged out' in ls, ls
        c.wait(' 901 ')
        assert whois_account(eo, e.nick), 'logged out on e.test while split'
    finally:
        eo.send('CONNECT c.test')

    # once it's back, its client is logged out: e.test hears of the deletion
    # in the burst, and c.test sees the client still logged in to it.
    e.wait(' 901 ', t=20)
    w = client('dw', C_PORT)
    assert not whois_account(w, e.nick)

@test
def account_owner_drop():
    need_c()
    c, act = c_new_account('od')
    pos = c_log_size()
    ls = said(c, f'PRIVMSG NickServ :DROP {act} wrong-password', 'Wrong password')
    assert 'Wrong password' in ls, ls
    assert plain_ok(C_PORT, act, 'hunter2hunter2'), 'deleted with a wrong password'
    ls = said(c, 'PRIVMSG NickServ :DROP alice app-password-1', 'logged in to')
    assert 'You can only delete the account you are logged in to' in ls, ls
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'alice is gone'

    c.send(f'PRIVMSG NickServ :DROP {act} hunter2hunter2')
    c.wait(' 901 ', t=8)
    assert not plain_ok(C_PORT, act, 'hunter2hunter2'), 'the password still works'
    log = c_log_since(pos)
    assert f'gave the wrong password to delete account {act}' in log, log[-800:]
    assert f'deleted account {act} (1 logged out)' in log, log[-800:]
    assert 'wrong-password' not in log and 'hunter2hunter2' not in log, \
        'a password is in the log'

@test
def account_delete_asks_the_hook():
    # c.test with the fake registration hook: deleting asks it to remove the
    # account from the directory, and says so when it won't.
    need_c()
    if not HOOK_PORT:
        raise Skip('no fake registration hook')
    with open(c_conf()) as f:
        original = f.read()
    hooked = original.replace('[ accounts ]', '[ accounts ]\n'
        f"    register_url    = 'http://127.0.0.1:{HOOK_PORT}/register'\n"
        "    register_secret = 'hook-secret'")
    o = oper('dh', C_PORT)
    try:
        c_rehash(o.sock, hooked)
        _, act = c_new_account('gone')
        _, kept = c_new_account('keep')
        ls = said(o, f'ACCOUNTS DELETE {act}', 'directory')
        assert f'{act} was removed from the directory' in ls, ls
        info, good = HOOK_CALLS[-1]
        assert good and info == {'action': 'delete', 'account': act,
                                 'server': 'c.test'}, HOOK_CALLS[-1]
        ls = said(o, f'ACCOUNTS DELETE {kept}', 'directory')
        assert f'{kept} was left in the directory: That one stays' in ls, ls
    finally:
        c_rehash(o.sock, original)

@test
def account_sync_register_and_certfp():
    # registered on e.test, logged in to on c.test, and a certificate added
    # on c.test shows up on e.test.
    need_e()
    e = client('sy', E_PORT, caps=['draft/account-registration'])
    act = nick('sy')
    e.send(f'REGISTER {act} * hunter2hunter2')
    e.wait(' 900 ', t=8)
    c = logged_in('sy', C_PORT, act)
    fp = hashlib.sha256(act.encode()).hexdigest()
    c.send(f'CERTFP ADD {fp}')
    c.wait(fp)
    o = oper('sy', E_PORT)
    end = time.time() + 5
    while time.time() < end:
        ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
        if 'Certificates: 1' in ls:
            break
        time.sleep(0.5)
    assert 'Certificates: 1' in ls, f'certificate not on e.test: {ls}'
    assert find(ls, lambda l: l.startswith('Registered: ') and
                l.endswith(' on e.test')), ls

    # the password changed on c.test works on e.test
    said(c, 'PRIVMSG NickServ :SET PASSWORD changed-on-c', 'changed')
    time.sleep(0.5)
    assert plain_ok(E_PORT, act, 'changed-on-c'), 'new password not on e.test'
    assert not plain_ok(E_PORT, act, 'hunter2hunter2'), 'old password still works'

@test
def account_sync_delete_from_other_server():
    need_e()
    c, act = c_new_account('sd')
    o = oper('sd', E_PORT)
    ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
    assert f'Account {act} deleted; 1 client logged out' in ls, ls
    c.wait(' 901 ')
    time.sleep(0.5)
    assert not plain_ok(C_PORT, act, 'hunter2hunter2'), 'still works on c.test'
    _, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'BAD_ACCOUNT_NAME'), f'not held on c.test: {ls}'

@test
def account_sync_both_sides_of_a_split():
    # each side registers the same name during a split. once they're back,
    # the older registration wins on both, and whoever logged in to the
    # other one is logged out.
    need_e()
    act = nick('ss')
    eo = oper('ss', E_PORT)
    eo.send('SQUIT c.test :split for a test')
    end = time.time() + 10
    while time.time() < end and linked(C_PORT, 'e.test', nick('lw')):
        time.sleep(0.5)
    assert not linked(C_PORT, 'e.test', nick('lw')), 'e.test did not split'
    try:
        c = client('ss', C_PORT, caps=['draft/account-registration'])
        c.send(f'REGISTER {act} * older-password')
        c.wait(' 900 ', t=8)
        time.sleep(1.2)
        e = client('ss', E_PORT, caps=['draft/account-registration'])
        e.send(f'REGISTER {act} * newer-password')
        e.wait(' 900 ', t=8)
    finally:
        eo.send('CONNECT c.test')
    e.wait(' 901 ', t=20)
    time.sleep(1)
    assert plain_ok(E_PORT, act, 'older-password'), 'older one lost on e.test'
    assert not plain_ok(E_PORT, act, 'newer-password'), 'newer one kept on e.test'
    assert plain_ok(C_PORT, act, 'older-password'), 'older one lost on c.test'
    assert whois_account(client('sw', E_PORT), c.nick), 'c.test client logged out'

@test
def reload_by_hup_signal():
    if not LOG:
        raise Skip('JUNO_TEST_LOG is not set')
    import signal
    run = os.path.dirname(os.path.dirname(os.path.dirname(LOG)))
    hup = os.path.join(run, 'etc', 'HUP')
    with open(os.path.join(run, 'etc', 'juno.pid')) as f:
        pid = int(f.read().strip())
    c = client('rl', A, caps=[])
    pos = log_size()
    with open(hup, 'w') as f:
        f.write('reload\n')
    os.kill(pid, signal.SIGHUP)
    deadline = time.time() + 30
    while time.time() < deadline and 'by a HUP signal' not in log_since(pos):
        time.sleep(0.3)
    log = log_since(pos)
    assert 'reloaded by a HUP signal' in log, f'no reload notice: {log[-800:]}'
    assert 'Rehash success' not in log, f'it rehashed instead: {log[-800:]}'
    assert not os.path.exists(hup), 'etc/HUP was left behind'
    assert alive(c), 'a client connected before the reload was dropped'
    assert alive(client('rm', A, caps=[])), 'no new connections after the reload'
    assert not re.search(r'uncaught exception|DIE:', log), log[-800:]

# kill c.test without letting it shut down, start it again in the same
# directory, and wait until it takes clients
def restart_c():
    import signal, subprocess, atexit
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    with open(os.path.join(run, 'etc', 'juno.pid')) as f:
        pid = int(f.read().strip())
    os.kill(pid, signal.SIGKILL)
    time.sleep(1)
    with open(os.path.join(run, 'out.log'), 'ab') as out:
        p = subprocess.Popen(['perl', 'bin/ircd', run, 'NOFORK'], cwd=run,
                             stdout=out, stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            if alive(client('rs', C_PORT, caps=[])):
                return
        except Exception:
            time.sleep(0.5)
    raise AssertionError('c.test did not come back after the restart')

@test
def permanent_channel_survives_restart():
    # a permanent channel comes back after a restart, empty, with its time,
    # modes, list entries and topic. one that stopped being permanent doesn't.
    need_c()
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    o = oper('pc', C_PORT)
    o.send('JOIN #kept')
    o.wait(' 366 ')
    o.send('MODE #kept +Pkl sekrit 20')
    o.wait(' MODE #kept ')
    o.send('MODE #kept +b bad!*@*')
    o.wait(' MODE #kept ')
    o.send('TOPIC #kept :kept across restarts')
    o.wait(' TOPIC #kept ')
    o.send('MODE #kept')
    created = wait_for(o, lambda l: ' 329 ' in l).split()[-1]
    o.send('JOIN #gone')
    o.wait(' 366 ')
    o.send('MODE #gone +P')
    o.wait(' MODE #gone ')
    o.send('MODE #gone -P')
    o.wait(' MODE #gone ')
    o.send('PART #kept')
    o.send('PART #gone')
    o.wait(' PART #gone')
    o.sock.close()

    restart_c()

    c = client('pj', C_PORT, caps=[])
    def reply(cmd, until):
        mark = len(c.log)
        c.send(cmd)
        c.wait(until)
        return {l.split()[1]: l for l in c.log[mark:]}
    got = reply('JOIN #kept sekrit', ' 366 ')
    assert got.get('332', '').endswith(':kept across restarts'), f'topic: {got}'
    assert got['353'].split(':')[-1].split() == [c.nick], f'names: {got}'
    got = reply('MODE #kept', ' 329 ')
    modes = got['324'].split()
    assert set('Pkl') <= set(modes[4]) and 'sekrit' in modes and '20' in modes, \
        f'modes: {modes}'
    assert got['329'].split()[-1] == created, 'channel time changed'
    ban = reply('MODE #kept +b', ' 368 ')['367'].split()
    assert ban[4] == 'bad!*@*' and ban[5].startswith(o.nick + '!'), f'ban: {ban}'

    reply('JOIN #gone', ' 366 ')
    modes = reply('MODE #gone', ' 329 ')['324'].split()
    assert 'P' not in modes[4], f'#gone came back: {modes}'

@test
def backup_restores_onto_a_fresh_server():
    # bin/backup copies c.test's database while it runs. a fresh server,
    # f.test, with its own name and ports, started from the copy has the
    # accounts and permanent channels c.test had then, and nothing newer.
    need_c()
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    import shutil, subprocess, atexit
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    f = os.path.join(os.path.dirname(run), 'f')
    copy = os.path.join(os.path.dirname(run), 'backup.db')

    # an account and a permanent channel
    act = nick('bk')
    s, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS'), f'register: {ls}'
    s.close()
    o = oper('bk', C_PORT)
    o.send('JOIN #backup')
    o.wait(' 366 ')
    o.send('MODE #backup +P')
    o.wait(' MODE #backup ')
    o.send('TOPIC #backup :from the backup')
    o.wait(' TOPIC #backup ')

    got = subprocess.run(['perl', os.path.join(run, 'bin', 'backup'), run, copy],
                         capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, f'backup failed: {got.stdout}{got.stderr}'
    assert 'Backed up' in got.stdout, got.stdout
    assert os.stat(copy).st_mode & 0o077 == 0, 'others can read the copy'
    got = subprocess.run(['perl', os.path.join(run, 'bin', 'backup'), run, copy],
                         capture_output=True, text=True, timeout=60)
    assert got.returncode != 0 and 'already exists' in got.stderr, \
        f'overwrote the copy: {got.stdout}{got.stderr}'

    # registered after the backup, so not in the copy
    later = nick('bk')
    s, _, ls = register(C_PORT, f'{later} * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS'), f'register: {ls}'
    s.close()

    # f.test: c.test's configuration with its own name, id and port
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    for d in ('etc', 'db', os.path.join('var', 'log')):
        os.makedirs(os.path.join(f, d))
    for x in ('bin', 'lib', 'modules', 'VERSION'):
        os.symlink(os.path.realpath(os.path.join(run, x)), os.path.join(f, x))
    for x in ('default.conf', 'class.conf', 'ircd.motd.example'):
        shutil.copy(os.path.join(run, 'etc', x), os.path.join(f, 'etc', x))
    with open(c_conf()) as fh:
        conf = fh.read()
    conf, n1 = re.subn(r"^(\s*name\s*=\s*)'c\.test'", r"\1'f.test'", conf, flags=re.M)
    conf, n2 = re.subn(r'^(\s*id\s*=\s*)2[ \t]*$', r'\g<1>5', conf, flags=re.M)
    conf, n3 = re.subn(r'^(\s*)port\s*=\s*\[.*\][ \t]*$', rf'\1port = [ {port} ]',
                       conf, flags=re.M)
    conf, n4 = re.subn(r'^\s*ts6port\s*=.*\n', '', conf, flags=re.M)
    assert (n1, n2, n3, n4) == (1, 1, 1, 1), \
        f"c.test's configuration isn't as expected: {(n1, n2, n3, n4)}"
    with open(os.path.join(f, 'etc', 'ircd.conf'), 'w') as fh:
        fh.write(conf)
    shutil.copy(copy, os.path.join(f, 'db', 'conf.db'))

    with open(os.path.join(f, 'out.log'), 'ab') as out:
        p = subprocess.Popen(['perl', 'bin/ircd', f, 'NOFORK'], cwd=f,
                             stdout=out, stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    try:
        deadline, up = time.time() + 60, False
        while time.time() < deadline and not up:
            try:
                up = alive(client('fs', port, caps=[]))
            except Exception:
                time.sleep(0.5)
        assert up, 'f.test did not start'

        assert plain_ok(port, act, 'hunter2hunter2'), 'the account is not there'
        assert not plain_ok(port, later, 'hunter2hunter2'), \
            'an account registered after the backup is there'

        c = client('fj', port, caps=[])
        mark = len(c.log)
        c.send('JOIN #backup')
        c.wait(' 366 ')
        got = {l.split()[1]: l for l in c.log[mark:]}
        assert got.get('332', '').endswith(':from the backup'), f'topic: {got}'
        mark = len(c.log)
        c.send('MODE #backup')
        c.wait(' 324 ')
        modes = find(c.log[mark:], lambda l: ' 324 ' in l)[0].split()
        assert 'P' in modes[4], f'#backup is not permanent: {modes}'
    finally:
        p.kill()
        p.wait()

@test
def reload_keeps_accounts():
    # c.test runs Account, the SASL agent. reloading it in place must leave
    # SASL working: the old SaslServ and numerics go before the new ones come.
    need_c()
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    import signal
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    with open(os.path.join(run, 'etc', 'juno.pid')) as f:
        pid = int(f.read().strip())
    with open(C_LOG, 'rb') as f:
        pos = len(f.read())
    with open(os.path.join(run, 'etc', 'HUP'), 'w') as f:
        f.write('reload\n')
    os.kill(pid, signal.SIGHUP)
    deadline = time.time() + 60
    log = ''
    while time.time() < deadline and 'by a HUP signal' not in log:
        time.sleep(0.3)
        with open(C_LOG, 'rb') as f:
            log = f.read()[pos:].decode('utf-8', 'replace')
    assert 'reloaded by a HUP signal' in log, f'no reload notice: {log[-800:]}'
    assert 'Initialization canceled' not in log, f'a module failed to load: {log[-1500:]}'
    assert 'nick collision' not in log, f'old SaslServ left behind: {log[-1500:]}'

    # a client that doesn't use SASL still registers.
    assert alive(client('rp', C_PORT, caps=[])), 'no registration after the reload'

    # SASL is still offered, and works.
    s = raw(C_PORT)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    assert find(ls, lambda l: ' LS ' in l and 'sasl=EXTERNAL,OAUTHBEARER,PLAIN' in l), \
        f'sasl after reload: {ls}'
    s, me, ls = c_register_as('alice', 'app-password-1')

# --- draft/oper-tag ---

OPER_TAG = ['message-tags', 'draft/oper-tag']

# the draft/oper tag on the first line c got after mark (an index into its log)
# which pred matches: None if there is no tag, '' if it has no value
def oper_tag_on(c, pred, mark):
    end = time.time() + 5
    while time.time() < end:
        got = find(c.log[mark:], pred)
        if got:
            return tags_of(got[0]).get('draft/oper')
        c.read(0.3)
    assert False, f'{c.nick}: nothing matched; log tail: {c.log[-5:]}'

def source_nick(line):
    return strip_tags(line).split(' ')[0][1:].split('!')[0]

def privmsg_from(n):
    return lambda l: cmd_of(l) == 'PRIVMSG' and source_nick(l) == n

# set [ users ] oper_tag on b.test, which doesn't save it to its file
def b_oper_tag(o, value):
    o.send(f'CONFSET b.test users/oper_tag :{value}')
    l = wait_for(o, lambda l: 'Set [ users ] oper_tag' in l and '<b.test>' in l)
    assert l, f'no reply to CONFSET oper_tag {value}'

@test
def oper_tag():
    o = oper('ot')
    la = client('ola', A, caps=OPER_TAG)            # a.test, oper_tag = on
    nb = client('onb', B, caps=OPER_TAG)            # b.test, not an oper
    ob = client('oob', B, caps=OPER_TAG)            # b.test, an oper
    ob.send('OPER admin test')
    ob.wait('You are now subscribed to')
    plain = client('opl', A, caps=['message-tags'])  # no draft/oper-tag
    u = client('ou', A, caps=[])                    # not an oper
    sv = services6()
    try:
        # log the oper in, so the tag can have a value
        sv.send(f':9SV ENCAP * SU {sv.uid(o.nick)} opacct')
        time.sleep(1)
        assert whois_account(la, o.nick), 'oper not logged in'

        # the draft/oper tag each client sees on a PRIVMSG from the oper
        def sent(*cs):
            marks = [len(c.log) for c in cs]
            for c in cs:
                o.send(f'PRIVMSG {c.nick} :hi')
            return [oper_tag_on(c, privmsg_from(o.nick), m)
                    for c, m in zip(cs, marks)]

        # by default, the tag has no value, from a local or remote oper
        assert sent(la, nb, ob) == ['', '', ''], 'default'
        assert sent(plain) == [None], 'sent without draft/oper-tag'

        # not from users who aren't opers
        mark = len(la.log)
        u.send(f'PRIVMSG {la.nick} :hi')
        assert oper_tag_on(la, privmsg_from(u.nick), mark) is None, \
            'from a non-oper'

        # on other commands too
        ch = f'#opertag{next(_n)}'
        join(ch, la)
        mark = len(la.log)
        o.send(f'JOIN {ch}')
        assert oper_tag_on(la, lambda l: cmd_of(l) == 'JOIN' and
                           source_nick(l) == o.nick, mark) == '', \
            'JOIN not tagged'

        # 'opers': the account, only for opers
        b_oper_tag(o, '"opers"')
        assert sent(nb, ob) == ['', 'opacct'], "'opers'"

        # 'all': the account, for everyone
        b_oper_tag(o, '"all"')
        assert sent(nb, ob) == ['opacct', 'opacct'], "'all'"

        # off: no tag at all
        b_oper_tag(o, 'off')
        assert sent(nb, ob) == [None, None], 'off'
    finally:
        b_oper_tag(o, 'on')
        sv.close()

@test
def oper_tag_from_ts6():
    la = client('otl', A, caps=OPER_TAG)
    f6 = Fake6()
    assert f6.ready, f'TS6 link failed: {f6.log}'
    try:
        n, m = nick('oto'), nick('otu')
        ou, uu = '9ZZAAAAOT', '9ZZAAAAOU'
        now = int(time.time())
        to, mark = f6.uid(la.nick), len(la.log)
        f6.send(f':9ZZ EUID {n} 1 {now} +io u fake.host 0 {ou} fake.host * :o',
                f':9ZZ EUID {m} 1 {now} +i u fake.host 0 {uu} fake.host * :u',
                f':{ou} PRIVMSG {to} :hi',
                f':{uu} PRIVMSG {to} :hi')
        assert oper_tag_on(la, privmsg_from(n), mark) == '', \
            'TS6 oper not tagged'
        assert oper_tag_on(la, privmsg_from(m), mark) is None, \
            'TS6 non-oper tagged'
    finally:
        f6.close()

# --- CONFSET keeps the configuration file in sync ---
# (A_CONF and a_conf() are defined above, with the #352 tests)

# the lines of a file that aren't blank, without trailing whitespace
def conf_lines(text):
    return [l.rstrip() for l in text.split('\n') if l.strip()]

@test
def confset_writes_config_file():
    if not A_CONF:
        raise Skip('JUNO_TEST_LOG not set')
    before = conf_lines(a_conf())
    o = oper('cs')

    # the value can't run code or start a comment when the file is parsed
    o.send('CONFSET a.test users/confset_test :"hi #x $ENV{HOME} @{[ die ]}"')
    l = wait_for(o, lambda l: 'Set [ users ] confset_test' in l)
    assert l, 'no reply to CONFSET'
    assert '(saved to ircd.conf)' in l, f'not saved: {l}'
    after = conf_lines(a_conf())
    new = [x for x in after if 'confset_test' in x]
    assert len(new) == 1 and new[0].split() == [
        'confset_test', '=', r'"hi', r'\x{23}x', r'\x{24}ENV{HOME}',
        r'\x{40}{[', 'die', ']}"'], f'written as {new}'

    # it went at the end of [ users ], and nothing else changed
    i = after.index(new[0])
    assert after[:i] + after[i + 1:] == before, 'other lines changed'
    assert after[i - 1].lstrip().startswith('client_tag_deny'), \
        f'not at the end of [ users ]: {after[i - 1]}'

    # CONFDEL takes it back out
    o.send('CONFDEL a.test users/confset_test')
    l = wait_for(o, lambda l: 'Set [ users ] confset_test' in l)
    assert l and '(saved to ircd.conf)' in l, f'not removed: {l}'
    assert conf_lines(a_conf()) == before, 'file differs after CONFDEL'

@test
def confset_writes_only_where_the_file_says():
    if not A_CONF:
        raise Skip('JUNO_TEST_LOG not set')
    before = a_conf()
    o = oper('cs')

    # b.test has no [ confset ] write_file, and turning it on from IRC
    # only reaches the database, so it still isn't saved
    for cmd in ('CONFSET b.test confset/write_file :on',
                'CONFSET b.test users/confset_remote :1'):
        o.send(cmd)
        l = wait_for(o, lambda l: 'Set [' in l and '<b.test>' in l)
        assert l, f'no reply from b.test to {cmd}'
        assert 'saved' not in l, f'b.test saved it: {l}'
    assert a_conf() == before, "a.test's file changed"

    # include blocks are never written
    o.send('CONFSET a.test include/x.conf/key :1')
    l = wait_for(o, lambda l: 'was not saved' in l)
    assert l and 'include blocks' in l, f'include written: {l}'
    assert a_conf() == before, 'file changed for an include block'

# --- WebSocket ---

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

# --- draft/ICON in RPL_ISUPPORT ---

# the values of an ISUPPORT token that c sees in 005 after VERSION
def isupport_values(c, token):
    mark = len(c.log)
    c.send('VERSION')
    c.wait(' 005 ')
    c.read(0.5)
    return [t.split('=', 1)[1] if '=' in t else ''
            for l in find(c.log[mark:], lambda l: ' 005 ' in l)
            for t in strip_tags(l).split(' :')[0].split()[3:]
            if t.split('=', 1)[0] == token]

# b.test's [ server ] icon is set with CONFSET, which b.test doesn't save
@test
def icon_isupport():
    o = oper('ic', B)
    assert isupport_values(o, 'draft/ICON') == [], 'advertised without icon'
    def set_icon(value):
        o.send(f'CONFSET b.test server/icon :{value}')
        assert wait_for(o, lambda l: 'Set [ server ] icon' in l), \
            f'no reply to CONFSET {value}'
    try:
        url = 'https://example.org/icon.png?size={size}'
        set_icon(f'"{url}"')
        vals = isupport_values(o, 'draft/ICON')
        assert vals == [url], f'draft/ICON is {vals}'

        # not a URL: left out
        set_icon('"not a url"')
        vals = isupport_values(o, 'draft/ICON')
        assert vals == [], f'bad icon advertised: {vals}'
    finally:
        o.send('CONFDEL b.test server/icon')
        wait_for(o, lambda l: 'Set [ server ] icon' in l)
    assert isupport_values(o, 'draft/ICON') == [], 'advertised after CONFDEL'

# --- draft/message-redaction (the test servers' window is 4 seconds) ---

RC = 'draft/message-redaction'
RCAPS = ALL + [RC]

def redacts(ls):
    return find(ls, lambda l: cmd_of(l) == 'REDACT')

# send a line and return the msgid of its echo
def sent_msgid(c, line):
    c.send(line)
    word = line.split(' ')[1] if line.startswith('@') else line.split(' ')[0]
    l = wait_for(c, lambda l: cmd_of(l) == word)
    assert l and tags_of(l).get('msgid'), f'no echo of {line!r}: {l}'
    return tags_of(l)['msgid']

# a channel where o (on b.test) is the chanop, with a member and a client
# without the capability on each server
def redact_channel():
    o = client('ro', B, caps=RCAPS)
    a = client('ra', A, caps=RCAPS)
    x = client('rx', A, caps=ALL)
    c = client('rc', B, caps=RCAPS)
    d = client('rd', B, caps=ALL)
    ch = f'#rd{next(_n)}'
    join(ch, o)
    join(ch, a, x, c, d)
    return ch, o, a, x, c, d

@test
def redact_own_messages():
    assert RC in CAPS, f'{RC} not offered: {sorted(CAPS)}'
    ch, o, a, x, c, d = redact_channel()
    for line in (f'PRIVMSG {ch} :oops', f'NOTICE {ch} :oops',
                 f'@+draft/react=x TAGMSG {ch}'):
        msgid = sent_msgid(a, line)
        drain(o, x, c, d, t=0.3)
        a.send(f'REDACT {ch} {msgid} :my bad')
        la, lo, lx, lc, ld = drain(a, o, x, c, d, t=1.2)
        for who, ls in (('self', la), ('chanop', lo), ('remote', lc)):
            r = redacts(ls)
            assert r and strip_tags(r[0]).startswith(f':{a.nick}!'), f'{who}: {ls}'
            assert params_of(r[0]) == [ch, msgid, 'my bad'], f'{who}: {r}'
        assert not redacts(lx) and not redacts(ld), f'sent without the cap: {lx} {ld}'

    # a private message to a user on the other server, without a reason
    msgid = sent_msgid(a, f'PRIVMSG {c.nick} :psst')
    a.send(f'REDACT {c.nick} {msgid}')
    la, lc = drain(a, c, t=1.2)
    r = redacts(lc)
    assert r and params_of(r[0]) == [c.nick, msgid], f'remote target: {lc}'
    assert redacts(la), f'no REDACT back: {la}'

    # it's gone now
    a.send(f'REDACT {c.nick} {msgid}')
    assert wait_for(a, lambda l: 'FAIL REDACT UNKNOWN_MSGID' in l), 'redacted twice'

@test
def redact_by_chanop_on_other_server():
    ch, o, a, x, c, d = redact_channel()
    msgid = sent_msgid(a, f'PRIVMSG {ch} :spam')
    time.sleep(5)
    o.send(f'REDACT {ch} {msgid} spam')
    la, lo, lx, lc, ld = drain(a, o, x, c, d, t=1.2)
    for who, ls in (('author', la), ('chanop', lo), ('member', lc)):
        r = redacts(ls)
        assert r and strip_tags(r[0]).startswith(f':{o.nick}!'), f'{who}: {ls}'
        assert params_of(r[0]) == [ch, msgid, 'spam'], f'{who}: {r}'
    assert not redacts(lx) and not redacts(ld), f'sent without the cap: {lx} {ld}'

@test
def redact_forbidden():
    ch, o, a, x, c, d = redact_channel()
    msgid = sent_msgid(a, f'PRIVMSG {ch} :mine')
    c.send(f'REDACT {ch} {msgid}')
    l = wait_for(c, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:4] == ['REDACT', 'REDACT_FORBIDDEN', ch, msgid], l

    # the recipient of a private message can't redact it either
    msgid = sent_msgid(a, f'PRIVMSG {c.nick} :mine too')
    c.send(f'REDACT {c.nick} {msgid}')
    l = wait_for(c, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:4] == ['REDACT', 'REDACT_FORBIDDEN', c.nick, msgid], l
    ls = drain(a, o, x, d)
    assert not any(redacts(l) for l in ls), f'REDACT sent anyway: {ls}'

@test
def redact_window_expired():
    ch, o, a, x, c, d = redact_channel()
    msgid = sent_msgid(a, f'PRIVMSG {ch} :old news')
    time.sleep(5)
    a.send(f'REDACT {ch} {msgid}')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:5] == \
        ['REDACT', 'REDACT_WINDOW_EXPIRED', ch, msgid, '4'], l
    ls = drain(o, x, c, d)
    assert not any(redacts(l) for l in ls), f'REDACT sent anyway: {ls}'

@test
def redact_unknown_msgid_and_target():
    ch, o, a, x, c, d = redact_channel()
    a.send(f'REDACT {ch} no-such-msgid')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:4] == ['REDACT', 'UNKNOWN_MSGID', ch, 'no-such-msgid'], l

    # someone outside the channel isn't told that the message exists
    msgid = sent_msgid(a, f'PRIVMSG {ch} :members only')
    e = client('re', A, caps=RCAPS)
    e.send(f'REDACT {ch} {msgid}')
    l = wait_for(e, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[1] == 'UNKNOWN_MSGID', l

    # nor is a message found under the wrong target
    a.send(f'REDACT {c.nick} {msgid}')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[1] == 'UNKNOWN_MSGID', l

    a.send(f'REDACT #nowhere{next(_n)} {msgid}')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[1] == 'INVALID_TARGET', l
    ls = drain(o, x, c, d)
    assert not any(redacts(l) for l in ls), f'REDACT sent anyway: {ls}'

    # without the capability, there's no such command
    x.send(f'REDACT {ch} {msgid}')
    assert wait_for(x, lambda l: ' 421 ' in l and 'REDACT' in l), 'no 421'

# +l nan isn't a limit. it used to be set as NaN, and then no one could join.
@test
def limit_rejects_nan():
    op = client('ln', caps=[])
    ch = f'#ln{next(_n)}'
    join(ch, op)
    for bad in ('nan', 'NaN', '-5', 'x'):
        op.send(f'MODE {ch} +l {bad}')
    drain(op)
    modes = chan_state(op, ch)[0]
    assert modes and 'l' not in modes[0][1], f'limit set: {modes}'
    u = client('lu', caps=[])
    u.send(f'JOIN {ch}')
    l = wait_for(u, lambda l: ' 366 ' in l or ' 471 ' in l)
    assert l and ' 366 ' in l, f'could not join: {l}'

    # a real limit still works
    op.send(f'MODE {ch} +l 2')
    op.wait(f' MODE {ch} +l 2')
    v = client('lv', caps=[])
    v.send(f'JOIN {ch}')
    l = wait_for(v, lambda l: ' 366 ' in l or ' 471 ' in l)
    assert l and ' 471 ' in l, f'joined a full channel: {l}'

@test
def ison_space_separated_trailing():
    a = client('ia')
    b = client('ib', B)
    drain(a, b)
    missing = nick('nobody')

    # nicks as separate parameters, and space-separated in the trailing one
    for line in (f'ISON {a.nick} {b.nick} {missing}',
                 f'ISON :{a.nick} {b.nick} {missing}',
                 f'ISON {a.nick} :{b.nick}  {missing}'):
        a.send(line)
        l = wait_for(a, lambda l: cmd_of(l) == '303')
        assert l, f'no 303 for {line}'
        assert sorted(params_of(l)[-1].split()) == sorted([a.nick, b.nick]), l

# RFC 2812 3.6.8: each reply is <nick>['*']'='<'+'|'-'><user>@<host>,
# with no nick! before the user@host
@test
def userhost_reply_format():
    c, t = client('uh'), client('ut')
    t.send('AWAY :gone')
    t.wait(' 306 ')
    c.send(f'WHOIS {t.nick}')
    w = params_of(c.wait(' 311 '))
    c.send(f'USERHOST {c.nick} {t.nick} nobody{next(_n)}')
    l = c.wait(' 302 ')
    got = params_of(l)[-1].split()
    assert got == [f'{c.nick}=+{w[2]}@{w[3]}', f'{t.nick}=-{w[2]}@{w[3]}'], l

print()
fails = [r for r in results if not r[1]]
print(f"{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
