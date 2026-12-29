# What a TS6 services server may and may not do.
from lib.harness import *
from lib.common import *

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
