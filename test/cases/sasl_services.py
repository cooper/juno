# SASL through a services server.
from lib.harness import *
from lib.common import *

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
