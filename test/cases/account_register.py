# Registering an account from IRC.
from lib.harness import *
from lib.common import *
from lib.accounts import *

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
    assert f'\x02{c.nick.lower()}\x02' in l, f'the bold was lost: {l!r}'
    c.send(f'WHOIS {c.nick}')
    assert params_of(c.wait(' 330 '))[2] == c.nick.lower()
    assert plain_ok(C_PORT, c.nick, 'nickserv-pw-1')

    c.send('PRIVMSG NickServ :SET PASSWORD nickserv-pw-2')
    l = c.wait('NOTICE', t=8)
    assert 'changed' in l, l
    assert plain_ok(C_PORT, c.nick, 'nickserv-pw-2')
    assert not plain_ok(C_PORT, c.nick, 'nickserv-pw-1')

    # the whole rest of the line is the password, not its first word
    c.send('PRIVMSG NickServ :SET PASSWORD nickserv-pw-3 with  more ')
    l = c.wait('NOTICE', t=8)
    assert 'changed' in l, l
    assert plain_ok(C_PORT, c.nick, 'nickserv-pw-3 with  more')
    assert not plain_ok(C_PORT, c.nick, 'nickserv-pw-3')

    d = client('ns', C_PORT)
    d.send('PRIVMSG NickServ :SET PASSWORD whatever-pw')
    assert 'logged in' in d.wait('NOTICE')

    # REGISTER: with no email, the password can have spaces
    e = client('ns', C_PORT)
    e.send('PRIVMSG NickServ :REGISTER nickserv-pw-4 has spaces')
    assert 'registered' in e.wait('NOTICE'), e.log[-3:]
    assert plain_ok(C_PORT, e.nick, 'nickserv-pw-4 has spaces')
    assert not plain_ok(C_PORT, e.nick, 'nickserv-pw-4')

    # a password and an email
    f = client('ns', C_PORT)
    f.send('PRIVMSG NickServ :REGISTER nickserv-pw-5 someone@example.org')
    assert 'registered' in f.wait('NOTICE'), f.log[-3:]
    assert plain_ok(C_PORT, f.nick, 'nickserv-pw-5')

    # with spaces and an email, or the two the wrong way around, there's no
    # telling where the password ends. nothing is registered.
    for args in ('nickserv-pw-6 has spaces someone@example.org',
                 'someone@example.org nickserv-pw-6'):
        g = client('ns', C_PORT)
        g.send(f'PRIVMSG NickServ :REGISTER {args}')
        l = g.wait('NOTICE')
        assert 'REGISTER * <email>' in l, f'{args}: {l}'
        g.send(f'WHOIS {g.nick}')
        assert not find(g.read(1), lambda l: ' 330 ' in l), f'{args}: registered'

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
    calls = len(HOOK_CALLS)
    _, n, ls = register(D_PORT, '* * hunter2hunter2')
    assert reg_reply(ls, 'TEMPORARILY_UNAVAILABLE') and \
        find(ls, lambda l: 'TLS' in l), f'plaintext registration: {ls}'
    assert not HOOK_CALLS[calls:], HOOK_CALLS[calls:]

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
