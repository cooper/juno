# Built-in accounts as seen from TS6 servers.
from lib.harness import *
from lib.common import *
from lib.accounts import *

C_TS6 = int(os.environ.get('JUNO_TEST_C_TS6') or 0)

# fake6.test linked to c.test. returns it and our agent's TS6 UID.
def c_fake6():
    f = Fake6(C_TS6)
    assert f.ready, f'TS6 link to c.test failed: {f.log}'
    return f, f.uid('SaslServ')

# a line a fake server got, whether already read or still coming
def seen(f, pred):
    return (find(f.log, pred) or [f.wait(pred)])[-1]

def ts6_sasl(f, agent, uid, mode, *args):
    f.send(f':9ZZ ENCAP c.test SASL {uid} {agent} {mode} ' + ' '.join(args))

@test
def account_ts6_external():
    need_c()
    fp = hashlib.sha256(b'another test certificate').hexdigest()
    c = c_alice()
    c.send(f'CERTFP ADD {fp}')
    c.wait(fp)
    f, agent = c_fake6()
    try:
        assert find(f.log, lambda l: 'MECHLIST' in l and 'OAUTHBEARER' in l), \
            'no MECHLIST in the burst'
        uid = '9ZZAAAAAX'
        ts6_sasl(f, agent, uid, 'H', 'some.host', '127.0.0.1')
        ts6_sasl(f, agent, uid, 'S', 'EXTERNAL', fp)
        l = f.wait(lambda l: f' SASL {agent} {uid} C ' in l)
        assert l and l.endswith(' C +'), f'no challenge: {f.log[-5:]}'
        ts6_sasl(f, agent, uid, 'C', '+')
        l = seen(f, lambda l: ' SVSLOGIN ' in l)
        assert l and l.split()[-5:] == [uid, '*', '*', '*', 'alice'], f'SVSLOGIN: {l}'
        l = seen(f, lambda l: f' SASL {agent} {uid} D ' in l)
        assert l and l.endswith(' D S'), f'not done: {f.log[-5:]}'
    finally:
        f.close()

@test
def account_ts6_plain_failure():
    need_c()
    f, agent = c_fake6()
    try:
        uid = '9ZZAAAAAY'
        ts6_sasl(f, agent, uid, 'S', 'PLAIN')
        f.wait(lambda l: f' SASL {agent} {uid} C +' in l)
        ts6_sasl(f, agent, uid, 'C', b64('\0alice\0nope'))
        l = seen(f, lambda l: f' SASL {agent} {uid} D ' in l)
        assert l and l.endswith(' D F'), f'not failed: {f.log[-5:]}'
        assert not find(f.log, lambda l: f'SVSLOGIN {uid}' in l), 'logged in anyway'
    finally:
        f.close()

@test
def account_login_reaches_ts6():
    need_c()
    f, agent = c_fake6()
    try:
        c = C(nick('ct'), C_PORT, caps=['sasl'])
        cuid = f.uid(c.nick)
        c.send('AUTHENTICATE PLAIN')
        c.wait('AUTHENTICATE +')
        c.send('AUTHENTICATE ' + b64('\0alice\0app-password-1'))
        c.wait(' 903 ')
        l = seen(f, lambda l: f' SU {cuid} alice' in l)
        assert l, f'no ENCAP * SU: {f.log[-5:]}'

        # someone who logged in before registering is introduced logged in
        s = raw(C_PORT)
        sasl_start(s, 'PLAIN')
        authenticate(s, '\0bob\0app-password-2')
        s.sendall(b'CAP END\r\n')
        l = seen(f, lambda l: cmd_of(l) == 'EUID' and params_of(l)[9] == 'bob')
        assert l, f'EUID without the account: {f.log[-5:]}'
    finally:
        f.close()

@test
def account_services_not_sent_over_jelp():
    # each server running Account has its own SaslServ and NickServ, which
    # other juno servers never hear about. accounts don't go over this
    # plaintext link either: fake.test's connect block doesn't allow it.
    need_c()
    f = Fake(C_PORT)
    try:
        assert f.ready, f'JELP link to c.test failed: {f.log}'
        f.read(1.5)
        for n in ('SaslServ', 'NickServ'):
            assert not find(f.log, lambda l: cmd_of(l) == 'UID' and
                            params_of(l)[3] == n), f'{n} sent over JELP: {f.log}'
        assert not find(f.log, lambda l: cmd_of(l) in ('ACCT', 'ACCTINFO', 'ACCTDEL')), \
            f'accounts sent over a plaintext link: {f.log}'
    finally:
        f.close()
