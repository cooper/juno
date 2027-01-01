# Requiring an account to connect ([ users ] require_account), and draft/ACCOUNTREQUIRED.
from lib.harness import *
from lib.common import *
from lib.accounts import *

def isupport_has(lines, token):
    return find(numerics(lines, '005'), lambda l: token in strip_tags(l).split())

# draft/ACCOUNTREQUIRED in ISUPPORT before registration, with extended-isupport
def account_required_prereg(port):
    s = raw(port)
    s.sendall(f'CAP LS 302\r\nCAP REQ :{EI}\r\n'.encode())
    raw_read(s, 0.8)
    s.sendall(b'ISUPPORT\r\n')
    ls = raw_read(s, 1)
    s.close()
    assert numerics(ls, '005'), f'no 005 before registration: {ls}'
    return bool(isupport_has(ls, 'draft/ACCOUNTREQUIRED'))

@test
def account_required_to_connect():
    # with [ users ] require_account on, only clients that log in (SASL or
    # REGISTER before connecting) can connect, and they see the token. a
    # class can turn it off for the users it matches.
    need_c()
    conf = c_conf()
    with open(conf) as f:
        original = f.read()
    assert '[ users ]\n' in original, 'c.test is not set up as expected'
    required = original.replace('[ users ]\n',
                                '[ users ]\n    require_account = on\n', 1)
    oper, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), 'carol is not an oper'
    assert not isupport_has(ls, 'draft/ACCOUNTREQUIRED'), \
        f'token advertised while off: {numerics(ls, "005")}'
    assert not account_required_prereg(C_PORT), 'token advertised while off'
    rehash = lambda text: c_rehash(oper, text)
    try:
        rehash(required)

        # with extended-isupport, clients can see it before registering
        assert account_required_prereg(C_PORT), \
            'no draft/ACCOUNTREQUIRED before registration'

        # no CAP at all: a notice, and gone
        s = raw(C_PORT)
        s.sendall(f'NICK {nick("ar")}\r\nUSER u 0 * :r\r\n'.encode())
        ls = raw_read(s, 1.5)
        assert not numerics(ls, '001'), f'registered without an account: {ls}'
        assert find(ls, lambda l: 'NOTICE' in l and 'ACCOUNT_REQUIRED' in l), ls
        assert '<closed>' in ls, f'still connected: {ls}'

        # CAP END without logging in: FAIL, and gone
        s = raw(C_PORT)
        s.sendall(f'CAP LS 302\r\nNICK {nick("ar")}\r\nUSER u 0 * :r\r\n'
                  'CAP REQ :standard-replies\r\n'.encode())
        raw_read(s, 0.8)
        s.sendall(b'CAP END\r\n')
        ls = raw_read(s, 1.5)
        assert not numerics(ls, '001'), f'registered without an account: {ls}'
        assert find(ls, lambda l: cmd_of(l) == 'FAIL' and
                    params_of(l)[:2] == ['*', 'ACCOUNT_REQUIRED']), ls
        assert '<closed>' in ls, f'still connected: {ls}'

        # SASL: in, with the token
        _, _, ls = c_register_as('bob', 'app-password-2')
        assert isupport_has(ls, 'draft/ACCOUNTREQUIRED'), \
            f'no draft/ACCOUNTREQUIRED: {numerics(ls, "005")}'

        # REGISTER before connecting: in
        s, n, ls = register(C_PORT, '* * hunter2hunter2')
        assert reg_reply(ls, 'SUCCESS', n), f'no REGISTER SUCCESS: {ls}'
        s.sendall(b'CAP END\r\n')
        ls = raw_read(s, 2)
        assert numerics(ls, '001'), f'not registered after REGISTER: {ls}'
        assert isupport_has(ls, 'draft/ACCOUNTREQUIRED'), numerics(ls, '005')

        # a class that turns it off for the test clients' address
        rehash(required + """
[ class: noaccount ]
    extends         = 'users'
    allow_users     = '*@127.0.0.1'
    require_account = off
""")
        c = client('an', C_PORT)
        assert not isupport_has(c.log, 'draft/ACCOUNTREQUIRED'), \
            'token advertised to a user who needed no account'

        # the class isn't known before registration, so with any class that
        # lets users in without an account, the token waits for registration
        assert not account_required_prereg(C_PORT), \
            'token advertised before registration with an exempt class'
    finally:
        rehash(original)
    c = client('ao', C_PORT)    # would time out waiting for 001 if still on
    assert not isupport_has(c.log, 'draft/ACCOUNTREQUIRED')
