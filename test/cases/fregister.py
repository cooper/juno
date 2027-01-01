# FREGISTER: opers with the fregister flag register accounts for others, who set
# the password with a setup code (NickServ SETPASS).
from lib.harness import *
from lib.common import *
from lib.accounts import *

# a client on port made an oper with only these flags
def granted(base, port, flags):
    op = oper(base + 'g', port)
    t = client(base, port, caps=[])
    op.send(f'GRANT {t.nick} {flags}')
    t.wait('You now have flags')
    return t

# the setup code in what FREGISTER said
def setup_code(ls):
    for l in ls:
        m = re.search(r'Setup code: ([0-9a-f]{20}),', l)
        if m:
            return m.group(1)
    raise AssertionError(f'no setup code: {ls}')

def setpass(c, act, code, password, until):
    return said(c, f'PRIVMSG NickServ :SETPASS {act} {code} {password}', until)

@test
def fregister_needs_the_flag():
    need_e()
    act = nick('nf')
    c = client('fn', C_PORT)
    c.send(f'FREGISTER {act}')
    l = wait_for(c, lambda l: ' 481 ' in l or 'Accounts:' in l)
    assert l and ' 481 ' in l, f'FREGISTER without being an oper: {l}'
    a = granted('fa', C_PORT, 'accounts')
    a.send(f'FREGISTER {act}')
    l = wait_for(a, lambda l: ' 481 ' in l or 'Accounts:' in l)
    assert l and ' 481 ' in l, f'FREGISTER with only the accounts flag: {l}'
    e = client('fn', E_PORT)
    for x in (c, a, e):
        ls = said(x, f'PRIVMSG NickServ :FREGISTER {act}', 'oper flag')
        assert 'You need the fregister oper flag for FREGISTER' in ls, ls
    o = oper('fn', C_PORT)
    ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
    assert 'Local password: none' in ls and 'Registered' not in ' '.join(ls), ls

@test
def fregister_and_set_up():
    need_e()
    o = oper('fr', C_PORT)
    act = nick('freg')
    pos = c_log_size()
    ls = said(o, f'FREGISTER {act} someone@example.org', 'Setup code')
    assert f'Account {act} registered' in ls, ls
    code = setup_code(ls)
    assert f'SETPASS {act} {code} <password>' in ' '.join(ls), ls

    # registered, but nobody can log in to it yet
    assert not plain_ok(C_PORT, act, code), 'the setup code is a password'
    ls = said(o, f'ACCOUNTS LIST {act}', 'matching')
    assert f'{act}: not set up, setup code pending' in ls, ls
    ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
    assert find(ls, lambda l: l.startswith('Registered: ') and
                f'by {o.nick} ' in l and l.endswith(' on c.test')), ls
    assert find(ls, lambda l: l.startswith(
        'Local password: not set; setup code good until ')), ls
    assert 'Email: someone@example.org' in ls, ls
    _, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'ACCOUNT_EXISTS'), f'registered over it: {ls}'

    # the person sets a password with the code, from another server, and is
    # logged in
    p = client('fp', E_PORT)
    ls = setpass(p, act, 'f' * 20, 'chosen-password', 'setup code')
    assert 'That is not a setup code for that account' in ls, ls
    ls = setpass(p, act, code, 'short', 'characters')
    assert 'Passwords must be at least 8 characters' in ls, ls
    ls = setpass(p, act, code.upper(), 'chosen-password', 'is set')
    assert f'The password for {act} is set. You are now logged in' in ls, ls
    assert find(p.log + p.read(1), lambda l: ' 900 ' in l), p.log[-5:]
    assert whois_account(client('fw', C_PORT), p.nick), 'not logged in'
    assert plain_ok(C_PORT, act, 'chosen-password'), 'the new password'

    # the code is used up
    q = client('fq', C_PORT)
    ls = setpass(q, act, code, 'another-password', 'setup code')
    assert 'That is not a setup code for that account' in ls, ls
    assert not plain_ok(C_PORT, act, 'another-password')
    ls = said(o, f'ACCOUNTS LIST {act}', 'matching')
    assert f'{act}: password; logged in from 1 client' in ls, ls
    ls = said(o, f'FREGISTER {act}', 'exists')
    assert f'{act} already exists' in ls, ls

    # registering one that hasn't been set up again gives a new code
    act2 = nick('freg')
    old = setup_code(said(o, f'FREGISTER {act2}', 'Setup code'))
    ls = said(o, f'FREGISTER {act2}', 'Setup code')
    assert f'New setup code for {act2}; the old one no longer works' in ls, ls
    new = setup_code(ls)
    ls = setpass(q, act2, old, 'second-password', 'setup code')
    assert 'That is not a setup code for that account' in ls, ls
    ls = setpass(q, act2, new, 'second-password', 'is set')
    assert f'The password for {act2} is set' in ' '.join(ls), ls
    assert find(q.log + q.read(1), lambda l: ' 900 ' in l), q.log[-5:]
    assert plain_ok(C_PORT, act2, 'second-password')

    # in c.test's log, without the codes or passwords. the first account was
    # set up on e.test, which is where that was logged.
    log = c_log_since(pos)
    for want in (f'registered account {act} (setup code)',
                 f'registered account {act2} (new setup code)',
                 f'Account {act2} was set up with its setup code by {q.nick} '):
        assert want in log, f'{want!r} not in {log[-1500:]}'
    for secret in (code, old, new, 'chosen-password', 'second-password'):
        assert secret not in log, f'{secret} is in the log'

@test
def fregister_checks_the_name():
    need_c()
    o = oper('fc', C_PORT)
    cases = [
        ('erin', "Can't register erin: That account already exists"),
        ('ERIN', "Can't register erin: That account already exists"),
        ('dirdown', "Can't register dirdown: The directory or registration "
                    'hook could not be asked'),
        ('carol', "carol is named in an oper block, so it can't be "
                  'registered from IRC'),
        ('bad!name', 'Account names may only have letters'),
    ]
    for act, want in cases:
        ls = said(o, f'FREGISTER {act}', want[:20])
        assert find(ls, lambda l: l.startswith(want)), f'{act}: {ls}'
        assert not find(ls, lambda l: 'Setup code' in l), f'{act}: {ls}'
    assert not plain_ok(C_PORT, 'erin', 'hunter2hunter2')

    # reserved names: refused with only fregister, allowed with
    # fregister_reserved (here, all flags)
    f = granted('ff', C_PORT, 'fregister')
    act = nick('staff-')
    ls = said(f, f'FREGISTER {act}', 'reserved')
    assert f'{act} is reserved. The fregister_reserved oper flag overrides that' in ls, ls
    ls = said(f, 'FREGISTER carol', 'oper block')
    assert find(ls, lambda l: 'named in an oper block' in l), ls
    ls = said(o, f'FREGISTER {act}', 'Setup code')
    assert f'Account {act} registered' in ls, ls

    # and recently deleted names, the same way
    act = nick('held')
    ls = said(o, f'FREGISTER {act}', 'Setup code')
    ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
    ls = said(f, f'FREGISTER {act}', 'recently')
    assert find(ls, lambda l: 'was deleted recently' in l), ls
    ls = said(o, f'FREGISTER {act}', 'Setup code')
    assert f'Account {act} registered' in ls, ls

@test
def fregister_with_a_hook():
    # d.test has a registration hook and no directory: the hook is asked,
    # its message goes to the oper, and there's a setup code too, since there
    # is no directory to log in through. the per-address limit doesn't apply.
    if not D_PORT:
        raise Skip('no d.test')
    o = oper('fh', D_PORT)
    for _ in range(3):              # d.test allows 2 registrations per address
        act = nick('fhook')
        ls = said(o, f'FREGISTER {act}', 'Setup code')
        assert f'Account {act} registered' in ls, ls
        assert 'The registration hook says: Finish setting up at ' \
            'https://example.org/welcome' in ls, ls
        info, good = HOOK_CALLS[-1]
        assert good and info['account'] == act and info['ip'] is None, info
        assert info['action'] == 'register' and \
            info['by'].startswith(f'{o.nick} ') and info['by'].endswith(' on d.test'), info
    p = client('fh', D_PORT)
    ls = setpass(p, act, setup_code(ls), 'chosen-password', 'is set')
    assert f'The password for {act} is set' in ' '.join(ls), ls
    assert plain_ok(D_PORT, act, 'chosen-password')

    ls = said(o, f'FREGISTER {nick("taken")}', 'register')
    assert find(ls, lambda l: l.endswith('That name is taken in the directory')), ls

@test
def fregister_hands_on_the_hook_link():
    # with a directory to log in through and a hook, the hook's link is what
    # the person needs; there's no setup code.
    need_c()
    if not HOOK_PORT:
        raise Skip('no fake registration hook')
    with open(c_conf()) as f:
        original = f.read()
    hooked = original.replace('[ accounts ]', '[ accounts ]\n'
        f"    register_url    = 'http://127.0.0.1:{HOOK_PORT}/register'\n"
        "    register_secret = 'hook-secret'")
    o = oper('fl', C_PORT)
    try:
        c_rehash(o.sock, hooked)
        act = nick('flink')
        ls = said(o, f'FREGISTER {act}', 'hook says')
        assert f'Account {act} registered' in ls, ls
        assert 'The registration hook says: Finish setting up at ' \
            'https://example.org/welcome' in ls, ls
        assert not find(ls + o.read(1), lambda l: 'Setup code' in l), ls
        assert HOOK_CALLS[-1][0]['account'] == act, HOOK_CALLS[-1]
        ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
        assert 'Local password: none' in ls, ls
        ls = said(o, f'FREGISTER {act}', 'exists')
        assert f'{act} already exists' in ls, ls
    finally:
        c_rehash(o.sock, original)
