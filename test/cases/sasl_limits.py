# Limits on SASL attempts against built-in accounts.
from lib.harness import *
from lib.common import *
from lib.accounts import *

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
