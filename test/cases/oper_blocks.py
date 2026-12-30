# Oper blocks: by account, and by password.
from lib.harness import *
from lib.common import *
from lib.accounts import *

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
