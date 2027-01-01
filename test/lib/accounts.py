# The built-in accounts fixture, for the tests of c.test, d.test and e.test: a fake
# LDAP server, a fake OAuth token endpoint and a fake registration hook, and the
# helpers for logging in and registering.
from lib.harness import *
from lib.common import *

import base64, json, hmac, threading, http.server, socketserver

C_PORT = int(os.environ.get('JUNO_TEST_C') or 0)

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

# log a client on c.test in as alice, returning it
def c_alice(base='cm', caps=('sasl',)):
    c = C(nick(base), C_PORT, caps=list(caps))
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0alice\0app-password-1'))
    c.wait(' 903 ')
    return c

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

def cap_ls(port):
    s = raw(port)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    s.close()
    return ' '.join(ls)

def c_log_size():
    with open(C_LOG, 'rb') as f:
        return len(f.read())

def c_log_since(pos):
    with open(C_LOG, 'rb') as f:
        return f.read()[pos:].decode('utf-8', 'replace')

E_PORT = int(os.environ.get('JUNO_TEST_E') or 0)

def need_e():
    need_c()
    if not E_PORT:
        raise Skip('no e.test')

# kill c.test (or another server run from a directory next to it) without
# letting it shut down, start it again in the same directory, and wait until
# it takes clients
def restart_c(name='c', port=None):
    import signal, subprocess, atexit
    port = port or C_PORT
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    run = os.path.join(os.path.dirname(run), name)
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
            if alive(client('rs', port, caps=[])):
                return
        except Exception:
            time.sleep(0.5)
    raise AssertionError(f'{name}.test did not come back after the restart')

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

__all__ = [n for n in dir() if not n.startswith('__')]
