# [ ssl ] required: no plain-text clients (#325).
from lib.harness import *
from lib.common import *

# set [ ssl ] key on a.test (undef deletes it)
def a_ssl_conf(o, key, value):
    cmd = 'CONFDEL a.test ssl/' + key if value is None else \
          f'CONFSET a.test ssl/{key} :{value}'
    o.send(cmd)
    assert wait_for(o, lambda l: f'Set [ ssl ] {key}' in l), \
        f'no reply to {cmd}'

# what a.test says to a registration on sock (plain or TLS)
def try_register(sock, n):
    sock.settimeout(0.2)
    sock.sendall(f'NICK {n}\r\nUSER u 0 * :tls required\r\n'.encode())
    ls, end = [], time.time() + 5
    while time.time() < end:
        ls += raw_read(sock, 0.5)
        if find(ls, lambda l: ' 001 ' in l or l == '<closed>'):
            break
    sock.close()
    return ls

def registered(ls):
    return bool(find(ls, lambda l: ' 001 ' in l))

@test
def tls_required():
    if not A_SSL:
        raise Skip('no TLS port (needs IO::Async::SSL and openssl)')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    o = oper('tr')
    try:
        # on, but every test client is on 127.0.0.1, which is exempt
        a_ssl_conf(o, 'required', 'on')
        ls = try_register(raw(A), nick('trl'))
        assert registered(ls), f'plain localhost client refused: {ls}'

        # without the exemption, plain text can't register and is told
        # where to reconnect
        a_ssl_conf(o, 'localhost_exempt', 'off')
        ls = try_register(raw(A), nick('trp'))
        assert not registered(ls), f'plain client registered: {ls}'
        err = find(ls, lambda l: l.startswith('ERROR '))
        assert err and 'requires TLS' in err[0] and str(A_SSL) in err[0], \
            f'no ERROR naming the TLS port: {ls}'
        assert '<closed>' in ls, f'plain client not disconnected: {ls}'

        # TLS clients register as usual
        s = ctx.wrap_socket(socket.create_connection(('127.0.0.1', A_SSL)))
        ls = try_register(s, nick('trs'))
        assert registered(ls), f'TLS client refused: {ls}'

        # servers share the plain port and aren't affected
        f = Fake()
        assert f.ready, f'plain server link refused: {f.log}'
        f.close()
    finally:
        # (CONFDEL would leave it undef, which is off, not the default)
        a_ssl_conf(o, 'localhost_exempt', 'on')
        a_ssl_conf(o, 'required', None)

    # off again: plain text registers
    ls = try_register(raw(A), nick('tro'))
    assert registered(ls), f'plain client refused after CONFDEL: {ls}'
