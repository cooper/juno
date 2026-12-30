# TLS versions.
from lib.harness import *
from lib.accounts import *

# the TLS version a handshake with at most version `top` settles on, or the
# error if the server refuses it.
def tls_handshake(port, top):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
    ctx.maximum_version = top
    if top < ssl.TLSVersion.TLSv1_2:
        ctx.set_ciphers('DEFAULT:@SECLEVEL=0')  # let our side offer it at all
    try:
        with ctx.wrap_socket(socket.create_connection(('127.0.0.1', port),
                                                      timeout=3)) as s:
            return s.version()
    except (ssl.SSLError, OSError) as e:
        return e

@test
def tls_min_version():
    if not A_SSL or not D_SSL:
        raise Skip('no TLS port (needs IO::Async::SSL and openssl)')

    # d.test's min_version is TLSv1.3: 1.2 is refused, 1.3 is fine
    v = tls_handshake(D_SSL, ssl.TLSVersion.TLSv1_2)
    assert not isinstance(v, str), f'TLS 1.2 accepted with min_version 1.3: {v}'
    v = tls_handshake(D_SSL, ssl.TLSVersion.TLSv1_3)
    assert v == 'TLSv1.3', f'TLS 1.3 handshake: {v}'

    # a.test has the default (TLSv1.2): 1.2 is fine, 1.1 is refused
    v = tls_handshake(A_SSL, ssl.TLSVersion.TLSv1_2)
    assert v == 'TLSv1.2', f'TLS 1.2 handshake: {v}'
    v = tls_handshake(A_SSL, ssl.TLSVersion.TLSv1_1)
    if isinstance(v, Exception) and 'NO_PROTOCOLS_AVAILABLE' in str(v):
        raise Skip("this Python's TLS library won't offer TLS 1.1")
    assert not isinstance(v, str), f'TLS 1.1 accepted by default: {v}'
